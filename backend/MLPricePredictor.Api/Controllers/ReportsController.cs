using Microsoft.AspNetCore.Mvc;
using MLPricePredictor.Application;
using MLPricePredictor.Infrastructure;

namespace MLPricePredictor.Api.Controllers;

[ApiController, Route("api/v1")]
public sealed class ReportsController(MlClient client) : ControllerBase
{
    [HttpGet("models")]
    public Task<ModelInfo[]> Models(CancellationToken token) => client.GetAsync<ModelInfo[]>("api/v1/models", token);

    [HttpGet("features")]
    public Task<Feature[]> Features(CancellationToken token) => client.GetAsync<Feature[]>("api/v1/features", token);

    [HttpGet("metrics")]
    public Task<MetricsReport> Metrics(CancellationToken token) => client.GetAsync<MetricsReport>("api/v1/metrics", token);

    [HttpGet("analytics")]
    public Task<Analytics> Analytics(CancellationToken token) => client.GetAsync<Analytics>("api/v1/analytics", token);

    [HttpGet("feature-importance")]
    public Task<Importance> Importance(CancellationToken token) =>
        client.GetAsync<Importance>("api/v1/feature-importance", token);

    [HttpGet("training-history")]
    public Task<TrainingHistory> Training(CancellationToken token) =>
        client.GetAsync<TrainingHistory>("api/v1/training-history", token);

    [HttpGet("examples")]
    public Task<Examples> Examples(CancellationToken token) => client.GetAsync<Examples>("api/v1/examples", token);
}
