using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using MLPricePredictor.Application;

namespace MLPricePredictor.Infrastructure;

public sealed class MlException(int statusCode) : Exception
{
    public int StatusCode { get; } = statusCode;
}

public sealed class MlClient(HttpClient http)
{
    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
    };

    public Task<T> GetAsync<T>(string path, CancellationToken token) =>
        SendAsync<T>(new HttpRequestMessage(HttpMethod.Get, path), token);

    public Task<Prediction> PredictAsync(Vehicle vehicle, CancellationToken token) =>
        SendAsync<Prediction>(new HttpRequestMessage(HttpMethod.Post, "api/v1/predict")
        {
            Content = JsonContent.Create(vehicle, options: Json)
        }, token);

    public Task<BatchPrediction> BatchAsync(BatchRequest batch, CancellationToken token) =>
        SendAsync<BatchPrediction>(new HttpRequestMessage(HttpMethod.Post, "api/v1/predict/batch")
        {
            Content = JsonContent.Create(batch, options: Json)
        }, token);

    private async Task<T> SendAsync<T>(HttpRequestMessage request, CancellationToken token)
    {
        using (request)
        try
        {
            using var response = await http.SendAsync(request, token);
            if (!response.IsSuccessStatusCode)
                throw new MlException(response.StatusCode switch
                {
                    HttpStatusCode.ServiceUnavailable => 503,
                    HttpStatusCode.GatewayTimeout or HttpStatusCode.RequestTimeout => 504,
                    HttpStatusCode.UnprocessableEntity when request.Method == HttpMethod.Post => 422,
                    _ => 502
                });
            return await response.Content.ReadFromJsonAsync<T>(Json, token) ?? throw new MlException(502);
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new MlException(504);
        }
        catch (HttpRequestException)
        {
            throw new MlException(503);
        }
        catch (JsonException)
        {
            throw new MlException(502);
        }
    }
}
