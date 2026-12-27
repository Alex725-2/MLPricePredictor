using System.Net;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using MLPricePredictor.Api;
using Xunit;

namespace MLPricePredictor.Api.Tests;

public sealed class RagTests
{
    [Fact]
    public async Task GatewayForwardsRequestAndSuccessfulAnswer()
    {
        var id = Guid.NewGuid().ToString();
        using var server = CreateServer(async (request, token) =>
        {
            Assert.Equal("/api/v1/chat", request.RequestUri!.AbsolutePath);
            Assert.Equal(id, request.Headers.GetValues("X-Correlation-ID").Single());
            var question = await request.Content!.ReadFromJsonAsync<JsonElement>(token);
            Assert.Equal("Проверка", question.GetProperty("question").GetString());
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = JsonContent.Create(new
                {
                    answer = "Ответ",
                    timings = new { total_ms = 25 },
                    usage = new { input_tokens = 2, output_tokens = 1 }
                })
            };
        });
        using var client = server.CreateClient();
        client.DefaultRequestHeaders.Add("X-Correlation-ID", id);

        using var response = await client.PostAsJsonAsync("/api/v1/rag/chat", new { question = "Проверка" });
        response.EnsureSuccessStatusCode();
        Assert.Equal(id, response.Headers.GetValues("X-Correlation-ID").Single());
        var result = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("Ответ", result.GetProperty("answer").GetString());
        Assert.Equal(25, result.GetProperty("timings").GetProperty("total_ms").GetInt32());
    }

    [Theory]
    [InlineData("text/html", "<html>private upstream data</html>")]
    [InlineData("application/json", "{")]
    [InlineData("application/json", "[]")]
    public async Task GatewayRejectsUnexpectedSuccess(string mediaType, string content)
    {
        using var server = CreateServer((_, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent(content, Encoding.UTF8, mediaType)
        }));
        using var client = server.CreateClient();
        using var response = await client.GetAsync("/api/v1/rag/documents");
        await AssertProblem(response, HttpStatusCode.BadGateway);
    }

    [Fact]
    public async Task GatewayReportsUpstreamTimeout()
    {
        using var server = CreateServer(async (_, token) =>
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, token);
            throw new InvalidOperationException();
        }, TimeSpan.FromMilliseconds(150));
        using var client = server.CreateClient();
        using var response = await client.GetAsync("/api/v1/rag/documents");
        await AssertProblem(response, HttpStatusCode.GatewayTimeout);
    }

    [Fact]
    public async Task CallerCancellationReachesRagTransport()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var cancelled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var server = CreateServer(async (_, token) =>
        {
            using var registration = token.Register(() => cancelled.TrySetResult());
            entered.TrySetResult();
            await Task.Delay(Timeout.InfiniteTimeSpan, token);
            throw new InvalidOperationException();
        });
        using var client = server.CreateClient();
        using var source = new CancellationTokenSource();
        var request = client.GetAsync("/api/v1/rag/documents", source.Token);

        await entered.Task.WaitAsync(TimeSpan.FromSeconds(5));
        source.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => request);
        await cancelled.Task.WaitAsync(TimeSpan.FromSeconds(5));
    }

    private static async Task AssertProblem(HttpResponseMessage response, HttpStatusCode status)
    {
        Assert.Equal(status, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var problem = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal((int)status, problem.GetProperty("status").GetInt32());
        Assert.Equal(response.Headers.GetValues("X-Correlation-ID").Single(),
            problem.GetProperty("correlation_id").GetString());
        Assert.DoesNotContain("private upstream data", problem.GetRawText());
    }

    private static WebApplicationFactory<Program> CreateServer(
        Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> send,
        TimeSpan? timeout = null) =>
        new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
                services.AddHttpClient<RagClient>(client => client.Timeout = timeout ?? TimeSpan.FromSeconds(15))
                    .ConfigurePrimaryHttpMessageHandler(() => new Stub(send))));

    private sealed class Stub(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> send)
        : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) =>
            send(request, token);
    }
}
