using System.Threading.RateLimiting;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.AspNetCore.RateLimiting;

namespace MLPricePredictor.Api;

internal sealed record RagQuota(string Name, int PerClient, int Overall, int Seconds);

internal static class RagProtection
{
    public const int LoginBytes = 8 * 1024;
    public const int GenerationBytes = 640 * 1024;
    public const int UploadBytes = 5 * 1024 * 1024 + 16 * 1024;

    public static readonly RagQuota Reads = new("read", 120, 600, 60);
    public static readonly RagQuota Progress = new("progress", 150, 600, 60);
    public static readonly RagQuota Generation = new("generation", 12, 36, 300);
    public static readonly RagQuota Login = new("login", 5, 30, 300);
    public static readonly RagQuota Writes = new("write", 20, 60, 60);

    public static void Configure(RateLimiterOptions options)
    {
        options.GlobalLimiter = PartitionedRateLimiter.CreateChained(
            PartitionedRateLimiter.Create<HttpContext, (string, string)>(context => Partition(context, false)),
            PartitionedRateLimiter.Create<HttpContext, (string, string)>(context => Partition(context, true)));
        options.OnRejected = (context, _) =>
        {
            var seconds = context.Lease.TryGetMetadata(MetadataName.RetryAfter, out var retry)
                ? (int)Math.Ceiling(retry.TotalSeconds)
                : context.HttpContext.GetEndpoint()?.Metadata.GetMetadata<RagQuota>()?.Seconds ?? 60;
            context.HttpContext.Response.Headers.RetryAfter = Math.Max(1, seconds).ToString(
                System.Globalization.CultureInfo.InvariantCulture);
            return new ValueTask(RagClient.WriteProblem(context.HttpContext, 429, "Превышена квота RAG"));
        };
    }

    private static RateLimitPartition<(string, string)> Partition(HttpContext context, bool global)
    {
        if (context.GetEndpoint()?.Metadata.GetMetadata<RagQuota>() is not { } quota)
            return RateLimitPartition.GetNoLimiter(("", ""));

        // Адрес из транспортного соединения, без доверия к браузерным заголовкам прокси.
        var client = global ? "" : context.Connection.RemoteIpAddress?.ToString() ?? "unknown";
        return RateLimitPartition.GetFixedWindowLimiter((quota.Name, client), _ => new()
        {
            PermitLimit = global ? quota.Overall : quota.PerClient,
            Window = TimeSpan.FromSeconds(quota.Seconds),
            QueueLimit = 0,
            AutoReplenishment = true
        });
    }

    public static async ValueTask<bool> LimitBody(HttpContext context, int limit)
    {
        if (context.Request.ContentLength > limit)
        {
            await RagClient.WriteProblem(context, 413, "Превышен размер запроса");
            return false;
        }
        if (context.Features.Get<IHttpMaxRequestBodySizeFeature>() is { IsReadOnly: false } feature)
            feature.MaxRequestBodySize = limit;
        return true;
    }
}
