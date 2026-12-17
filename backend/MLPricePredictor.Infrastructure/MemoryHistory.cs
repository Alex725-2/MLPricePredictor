using MLPricePredictor.Application;

namespace MLPricePredictor.Infrastructure;

public sealed class MemoryHistory(int capacity) : IPredictionHistoryRepository
{
    private readonly object gate = new();
    private readonly Queue<HistoryItem> entries = new();

    public Task AddAsync(IReadOnlyList<HistoryItem> items, CancellationToken token)
    {
        lock (gate)
        {
            token.ThrowIfCancellationRequested();
            foreach (var item in items)
            {
                entries.Enqueue(item);
                if (entries.Count > capacity) entries.Dequeue();
            }
        }
        return Task.CompletedTask;
    }

    public Task<HistoryPage> ListAsync(int page, int pageSize, CancellationToken token)
    {
        lock (gate)
        {
            token.ThrowIfCancellationRequested();
            var offset = (int)Math.Min(entries.Count, (long)(page - 1) * pageSize);
            var items = entries.Reverse().Skip(offset).Take(pageSize).ToArray();
            return Task.FromResult(new HistoryPage(page, pageSize, entries.Count, items));
        }
    }

    public Task<HistoryItem?> FindAsync(Guid id, CancellationToken token)
    {
        lock (gate)
        {
            token.ThrowIfCancellationRequested();
            return Task.FromResult(entries.FirstOrDefault(x => x.Id == id));
        }
    }
}
