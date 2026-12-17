namespace MLPricePredictor.Application;

public record HistoryItem(Guid Id, Guid RequestId, DateTimeOffset CreatedUtc, int BatchIndex,
    string PrimaryModel, string Currency, Vehicle Features, Estimate[] Predictions,
    IReadOnlyDictionary<string, string> ModelVersions, string[] Warnings);

public record HistoryPage(int Page, int PageSize, int Total, HistoryItem[] Items);

public interface IPredictionHistoryRepository
{
    Task AddAsync(IReadOnlyList<HistoryItem> items, CancellationToken token);
    Task<HistoryPage> ListAsync(int page, int pageSize, CancellationToken token);
    Task<HistoryItem?> FindAsync(Guid id, CancellationToken token);
}
