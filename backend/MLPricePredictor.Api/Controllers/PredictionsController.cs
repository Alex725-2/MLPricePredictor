using Microsoft.AspNetCore.Mvc;
using MLPricePredictor.Application;
using MLPricePredictor.Infrastructure;

namespace MLPricePredictor.Api.Controllers;

[ApiController, Route("api/v1/predict")]
public sealed class PredictionsController(MlClient client, IPredictionHistoryRepository history,
    ILogger<PredictionsController> logger) : ControllerBase
{
    [HttpPost]
    public async Task<Prediction> Predict(Vehicle vehicle, CancellationToken token)
    {
        var versions = await Versions(token);
        var response = await client.PredictAsync(vehicle, token);
        await Save(response, [new Result(response.Features, response.Predictions, response.Warnings)],
            versions, token);
        return response;
    }

    [HttpPost("batch")]
    public async Task<BatchPrediction> Batch(BatchRequest request, CancellationToken token)
    {
        var versions = await Versions(token);
        var response = await client.BatchAsync(request, token);
        if (response.Results?.Length != request.Vehicles.Length) throw new MlException(502);
        await Save(response, response.Results, versions, token);
        return response;
    }

    // Версии трёх joblib-моделей доступны только в каталоге FastAPI.
    private async Task<Dictionary<string, string>> Versions(CancellationToken token)
    {
        var catalog = await client.GetAsync<ModelInfo[]>("api/v1/models", token);
        string[] ids = ["dummy_regressor", "linear_regression", "random_forest", "catboost"];
        if (catalog.Length != ids.Length || catalog.Any(x => x is null || !x.Available ||
            string.IsNullOrWhiteSpace(x.Version) || x.IsPrimary != (x.ModelId == "catboost")) ||
            !ids.ToHashSet().SetEquals(catalog.Select(x => x.ModelId)))
            throw new MlException(502);
        return catalog.ToDictionary(x => x.ModelId, x => x.Version);
    }

    private async Task Save(Envelope response, Result[] results, Dictionary<string, string> versions,
        CancellationToken token)
    {
        if (response.PrimaryModel != "catboost" || response.ModelVersion != versions["catboost"]
            || response.RequestId == Guid.Empty || response.Currency != "USD" || response.Limitations is null)
            throw new MlException(502);

        var now = DateTimeOffset.UtcNow;
        var items = new List<HistoryItem>();
        foreach (var row in results)
        {
            if (row?.Features is null || row.Warnings is null || row.Predictions?.Length != versions.Count ||
                row.Predictions.Any(x => x is null || x.IsPrimary != (x.ModelId == "catboost") ||
                    !double.IsFinite(x.RawPredictionUsd) || x.IsValid != (x.RawPredictionUsd > 0) ||
                    (x.IsValid ? x.PredictionUsd != x.RawPredictionUsd : x.PredictionUsd is not null)) ||
                !versions.Keys.ToHashSet().SetEquals(row.Predictions.Select(x => x.ModelId)))
                throw new MlException(502);
            items.Add(new HistoryItem(Guid.NewGuid(), response.RequestId, now, items.Count,
                response.PrimaryModel, response.Currency, row.Features, row.Predictions, versions, row.Warnings));
        }
        await history.AddAsync(items, token);
        logger.LogInformation("Сохранено {Count} прогнозов, запрос FastAPI {RequestId}, время {PredictionMs} мс",
            items.Count, response.RequestId, response.PredictionMs);
    }
}
