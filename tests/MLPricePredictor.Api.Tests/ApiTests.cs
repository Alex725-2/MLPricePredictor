using System.Net;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using MLPricePredictor.Application;
using MLPricePredictor.Infrastructure;
using Xunit;

namespace MLPricePredictor.Api.Tests;

public sealed class ApiTests : IDisposable
{
    private static readonly object Car = new { year = 2015, odometer = 145400, manufacturer = "toyota",
        model = "camry", paint_color = "black" };
    private const string Predict = "/api/v1/predict";
    private const string History = "/api/v1/history";
    private readonly Stub stub = new();
    private readonly WebApplicationFactory<Program> server;
    private readonly HttpClient client;

    public ApiTests()
    {
        server = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.AddHttpClient<MlClient>().ConfigurePrimaryHttpMessageHandler(() => stub);
                services.AddSingleton<IPredictionHistoryRepository>(new MemoryHistory(3));
            }));
        client = server.CreateClient();
    }

    public void Dispose()
    {
        client.Dispose();
        server.Dispose();
    }

    [Theory]
    [InlineData("year", "1989")]
    [InlineData("year", "2028")]
    [InlineData("year", "\"2015\"")]
    [InlineData("odometer", "0")]
    [InlineData("odometer", "500001")]
    [InlineData("odometer", "1e999")]
    [InlineData("model", "null")]
    [InlineData("manufacturer", "\"  \"")]
    [InlineData("price", "1000")]
    [InlineData("VIN", "\"x\"")]
    public async Task InvalidInput(string key, string json)
    {
        var car = JsonSerializer.SerializeToNode(Car)!.AsObject();
        car[key] = System.Text.Json.Nodes.JsonNode.Parse(json);
        var response = await client.PostAsync(Predict, new StringContent(car.ToJsonString(), Encoding.UTF8, "application/json"));
        Assert.Equal(HttpStatusCode.UnprocessableEntity, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        Assert.Equal(0, stub.Calls);
    }

    [Fact]
    public async Task InvalidBatches()
    {
        foreach (var vehicles in new[] { Array.Empty<object>(), new object[] { null! },
                     Enumerable.Repeat(Car, 101).ToArray(), new object[] { new { year = 1999 } } })
        {
            var response = await client.PostAsJsonAsync(Predict + "/batch", new { vehicles });
            Assert.Equal(HttpStatusCode.UnprocessableEntity, response.StatusCode);
        }
        Assert.Equal(0, stub.Calls);
    }

    [Fact]
    public async Task SingleAndSerialization()
    {
        var id = Guid.NewGuid().ToString();
        client.DefaultRequestHeaders.Add("X-Correlation-ID", id);
        var response = await client.PostAsJsonAsync(Predict, Car);
        response.EnsureSuccessStatusCode();
        Assert.Equal(id, response.Headers.GetValues("X-Correlation-ID").Single());
        Assert.Equal(id, stub.Correlation);
        Assert.Equal("black", stub.Input.GetProperty("paint_color").GetString());
        var data = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("catboost", data.GetProperty("primary_model").GetString());
        var predictions = data.GetProperty("predictions");
        Assert.Equal(4, predictions.GetArrayLength());
        double[] expected = [100, 101, 102, 123.456789012345];
        for (var i = 0; i < predictions.GetArrayLength(); i++)
        {
            Assert.Equal(expected[i], predictions[i].GetProperty("prediction_usd").GetDouble());
            Assert.Equal(expected[i], predictions[i].GetProperty("raw_prediction_usd").GetDouble());
        }
        Assert.Equal(1, stub.Posts);
        var page = await client.GetFromJsonAsync<JsonElement>(History);
        var row = page.GetProperty("items")[0];
        Assert.Equal(data.GetProperty("request_id").GetGuid(), row.GetProperty("request_id").GetGuid());
        Assert.Equal(TimeSpan.Zero, row.GetProperty("created_utc").GetDateTimeOffset().Offset);
        Assert.Equal(4, row.GetProperty("model_versions").EnumerateObject().Count());
        var item = await client.GetFromJsonAsync<JsonElement>(History + "/" + row.GetProperty("id").GetGuid());
        Assert.Equal(row.GetRawText(), item.GetRawText());
    }

    [Fact]
    public async Task NegativePrimary()
    {
        stub.Negative = true;
        var response = await client.PostAsJsonAsync(Predict, Car);
        response.EnsureSuccessStatusCode();
        var data = await response.Content.ReadFromJsonAsync<JsonElement>();
        var primary = data.GetProperty("predictions")[3];
        Assert.True(primary.GetProperty("is_primary").GetBoolean());
        Assert.False(primary.GetProperty("is_valid").GetBoolean());
        Assert.Equal(-42d, primary.GetProperty("raw_prediction_usd").GetDouble());
        Assert.Equal(JsonValueKind.Null, primary.GetProperty("prediction_usd").ValueKind);
        Assert.NotEmpty(primary.GetProperty("warning").GetString()!);
    }

    [Fact]
    public async Task BatchAndPagination()
    {
        var response = await client.PostAsJsonAsync(Predict + "/batch", new { vehicles = Enumerable.Repeat(Car, 4) });
        response.EnsureSuccessStatusCode();
        var data = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(4, data.GetProperty("results").GetArrayLength());
        Assert.All(data.GetProperty("results").EnumerateArray(), row =>
            Assert.Equal(4, row.GetProperty("predictions").GetArrayLength()));
        Assert.Equal(1, stub.Posts);
        var page = await client.GetFromJsonAsync<JsonElement>(History + "?page=2&page_size=2");
        Assert.Equal(3, page.GetProperty("total").GetInt32());
        Assert.Equal(1, page.GetProperty("items").GetArrayLength());
        Assert.Equal(1, page.GetProperty("items")[0].GetProperty("batch_index").GetInt32());
        Assert.Equal(HttpStatusCode.UnprocessableEntity, (await client.GetAsync(History + "?page=0")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await client.GetAsync(History + "/" + Guid.NewGuid())).StatusCode);
    }

    [Theory]
    [InlineData(422, 422)]
    [InlineData(500, 502)]
    [InlineData(503, 503)]
    [InlineData(-1, 504)]
    [InlineData(-2, 503)]
    [InlineData(-3, 502)]
    public async Task FailureIsSafeAndNeverRetried(int error, int expected)
    {
        stub.Error = error;
        var response = await client.PostAsJsonAsync(Predict, Car);
        Assert.Equal(expected, (int)response.StatusCode);
        Assert.Equal(1, stub.Posts);
        Assert.DoesNotContain("private", await response.Content.ReadAsStringAsync());
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var page = await client.GetFromJsonAsync<JsonElement>(History);
        Assert.Equal(0, page.GetProperty("total").GetInt32());
    }

    [Fact]
    public async Task ReadinessAndHealth()
    {
        Assert.Equal(HttpStatusCode.OK, (await client.GetAsync("/ready")).StatusCode);
        stub.Error = -2;
        Assert.Equal(HttpStatusCode.ServiceUnavailable, (await client.GetAsync("/ready")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await client.GetAsync("/health")).StatusCode);
    }

    [Fact]
    public async Task Cors()
    {
        foreach (var origin in new[] { "http://localhost:5173", "https://other.example" })
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, "/health");
            request.Headers.Add("Origin", origin);
            var response = await client.SendAsync(request);
            Assert.Equal(origin == "http://localhost:5173", response.Headers.Contains("Access-Control-Allow-Origin"));
        }
    }

    [Fact]
    public async Task TimeoutDoesNotMaskCallerCancellation()
    {
        using var http = new HttpClient(new DelayedHandler())
        {
            BaseAddress = new Uri("http://localhost/"), Timeout = TimeSpan.FromMilliseconds(100)
        };
        var ml = new MlClient(http);
        var error = await Assert.ThrowsAsync<MlException>(() => ml.GetAsync<ServiceStatus>("ready", default));
        Assert.Equal(504, error.StatusCode);
        using var source = new CancellationTokenSource();
        source.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            ml.GetAsync<ServiceStatus>("ready", source.Token));
    }

    private sealed class DelayedHandler : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            await Task.Delay(TimeSpan.FromSeconds(5), token);
            return new HttpResponseMessage(HttpStatusCode.OK);
        }
    }

    private sealed class Stub : HttpMessageHandler
    {
        private static readonly string[] Ids = ["dummy_regressor", "linear_regression", "random_forest", "catboost"];
        public int Error;
        public int Calls;
        public int Posts;
        public bool Negative;
        public JsonElement Input;
        public string? Correlation;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Calls++;
            Correlation = request.Headers.GetValues("X-Correlation-ID").Single();
            var path = request.RequestUri!.AbsolutePath;
            if (path == "/api/v1/models")
                return Ok(Ids.Select(id => new { model_id = id, is_primary = id == "catboost",
                    version = "1.0", available = true }));
            if (request.Method == HttpMethod.Post) Posts++;
            if (Error == -1) throw new TaskCanceledException("private");
            if (Error == -2) throw new HttpRequestException("private");
            if (Error == -3) return Ok(new { invalid = true });
            if (Error > 0) return new HttpResponseMessage((HttpStatusCode)Error) { Content = new StringContent("private") };
            if (path == "/ready") return Ok(new { status = "ready" });
            Input = await request.Content!.ReadFromJsonAsync<JsonElement>(token);
            var predictions = Ids.Select((id, i) =>
            {
                var invalid = Negative && i == 3;
                double raw = invalid ? -42 : i == 3 ? 123.456789012345 : 100 + i;
                return new { model_id = id, model_name = id, raw_prediction_usd = raw,
                    prediction_usd = invalid ? (double?)null : raw, is_valid = !invalid,
                    is_primary = i == 3, warning = invalid ? "Ошибка цены" : null };
            }).ToArray();
            var envelope = new Dictionary<string, object>
            {
                ["request_id"] = Guid.NewGuid(), ["api_version"] = "1.0", ["model_version"] = "1.0",
                ["currency"] = "USD", ["primary_model"] = "catboost", ["prediction_ms"] = 1.5,
                ["limitations"] = Array.Empty<string>()
            };
            var warnings = Negative ? new[] { "Ошибка цены" } : Array.Empty<string>();
            if (path.EndsWith("/batch"))
                envelope["results"] = Input.GetProperty("vehicles").EnumerateArray()
                    .Select(features => new { features, predictions, warnings }).ToArray();
            else
            {
                envelope["features"] = Input;
                envelope["predictions"] = predictions;
                envelope["warnings"] = warnings;
            }
            return Ok(envelope);
        }

        private static HttpResponseMessage Ok(object body) =>
            new(HttpStatusCode.OK) { Content = JsonContent.Create(body) };
    }
}
