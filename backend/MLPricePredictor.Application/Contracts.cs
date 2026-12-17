using System.ComponentModel.DataAnnotations;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MLPricePredictor.Application;

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class Vehicle
{
    [Required, Range(1990, 2027)] public int? Year { get; init; }
    [Required, Range(1d, 500000d)] public double? Odometer { get; init; }
    [Required, MaxLength(128)] public string? Manufacturer { get; init; }
    [Required, MaxLength(128)] public string? Model { get; init; }
    [MaxLength(128)] public string? Condition { get; init; }
    [MaxLength(128)] public string? Cylinders { get; init; }
    [MaxLength(128)] public string? Fuel { get; init; }
    [MaxLength(128)] public string? Transmission { get; init; }
    [MaxLength(128)] public string? Drive { get; init; }
    [MaxLength(128)] public string? Type { get; init; }
    [MaxLength(128)] public string? PaintColor { get; init; }
    [MaxLength(128)] public string? TitleStatus { get; init; }
    [MaxLength(128)] public string? State { get; init; }
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class BatchRequest : IValidatableObject
{
    [Required, MinLength(1), MaxLength(100)]
    public Vehicle[] Vehicles { get; init; } = [];

    public IEnumerable<ValidationResult> Validate(ValidationContext context)
    {
        if (Vehicles.Any(v => v is null))
            yield return new ValidationResult("Автомобиль не может быть null.", ["vehicles"]);
    }
}

public record ModelInfo(string ModelId, string ModelName, string Version, string Algorithm,
    string Purpose, bool IsPrimary, bool Available, long Bytes, double LoadSeconds);
public record Feature(string Name, string Type, bool Required, string? Unit, int[]? Bounds,
    string[]? Categories, int? MaxLength, string? Default);
public record Estimate([property: JsonRequired] string ModelId, [property: JsonRequired] string ModelName,
    [property: JsonRequired] double RawPredictionUsd, [property: JsonRequired] double? PredictionUsd,
    [property: JsonRequired] bool IsPrimary, [property: JsonRequired] bool IsValid,
    [property: JsonRequired] string? Warning);
public record Result(Vehicle Features, Estimate[] Predictions, string[] Warnings);

public abstract class Envelope
{
    public required Guid RequestId { get; init; }
    public required string ApiVersion { get; init; }
    public required string ModelVersion { get; init; }
    public required string Currency { get; init; }
    public required string PrimaryModel { get; init; }
    public required double PredictionMs { get; init; }
    public required string[] Limitations { get; init; }
}

public sealed class Prediction : Envelope
{
    public required Vehicle Features { get; init; }
    public required Estimate[] Predictions { get; init; }
    public required string[] Warnings { get; init; }
}

public sealed class BatchPrediction : Envelope
{
    public required Result[] Results { get; init; }
}

public record ServiceStatus(string Status);

public record Scores(double MaeUsd, double RmseUsd, double R2, double MapePercent,
    double MedianAbsoluteErrorUsd, int NegativeCount, double NegativePercent, double MinUsd,
    double MaxUsd, double? MeanSignedErrorUsd);
public record SplitScores(Scores? Train, Scores Validation, Scores Test);
public record MetricsReport(string PrimaryModel, string SelectionReason, Dictionary<string, int> Rows,
    Dictionary<string, SplitScores> Metrics, JsonElement Comparison);
public record Point(double ActualUsd, double DummyRegressor, double LinearRegression,
    double RandomForest, double Catboost);
public record Analytics(JsonElement Dataset, Dictionary<string, JsonElement> TestErrors,
    Point[] TestActualVsPredicted, string[] Notes);
public record Importance(JsonElement RandomForest, JsonElement Catboost, string Explanation);
public record TrainingHistory(Dictionary<string, Dictionary<string, double[]>> History,
    int BestIteration, int IterationsRun, int TreeCount, string StopReason, JsonElement FitParams)
{
    [JsonExtensionData] public Dictionary<string, JsonElement>? Additional { get; init; }
}
public record Example(Vehicle Features, bool UnknownModel, double DummyRegressor,
    double LinearRegression, double RandomForest, double Catboost);
public record Examples(string Source, string Note, Example[] Rows);
