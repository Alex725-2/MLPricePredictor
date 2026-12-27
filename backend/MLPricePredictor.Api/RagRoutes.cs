namespace MLPricePredictor.Api;

public static class RagRoutes
{
    public static void MapRagRoutes(this WebApplication app)
    {
        var group = app.MapGroup("/api/v1/rag").WithTags("RAG").WithMetadata(RagProtection.Reads);
        group.MapGet("/diagnostics/settings", (HttpContext context, RagClient client) =>
            client.ForwardAsync(context, "diagnostics/settings"));
        group.MapGet("/documents", (HttpContext context, RagClient client, RagAdmin admin) =>
            client.ForwardAsync(context, "documents", admin.ReadToken(context)));

        foreach (var path in new[] { "documents/{id}/text", "documents/{id}/original" })
            group.MapGet("/" + path, (HttpContext context, RagClient client, string id) =>
                Guid.TryParse(id, out var guid)
                    ? client.ForwardAsync(context, path.Replace("{id}", guid.ToString()))
                    : RagClient.WriteProblem(context, 422, "Некорректный идентификатор RAG"));

        foreach (var path in new[] { "documents", "jobs" })
            group.MapGet($"/{path}/{{id}}", (HttpContext context, RagClient client, RagAdmin admin, string id) =>
                Guid.TryParse(id, out var guid)
                    ? client.ForwardAsync(context, $"{path}/{guid}", admin.ReadToken(context))
                    : RagClient.WriteProblem(context, 422, "Некорректный идентификатор RAG"));

        group.MapGet("/progress/{id}", (HttpContext context, RagClient client, string id) =>
            Guid.TryParse(id, out var guid)
                ? client.ForwardAsync(context, $"progress/{guid}")
                : RagClient.WriteProblem(context, 422, "Некорректный идентификатор RAG"))
            .WithMetadata(RagProtection.Progress);

        foreach (var path in new[] { "chat", "ask", "compare", "diagnostics/query" })
            group.MapPost("/" + path, async (HttpContext context, RagClient client) =>
            {
                if (await RagProtection.LimitBody(context, RagProtection.GenerationBytes))
                    await client.ForwardAsync(context, path);
            }).WithMetadata(RagProtection.Generation);

        group.MapGet("/documents/{documentId}/chunks/{chunkId}",
            (HttpContext context, RagClient client, string documentId, string chunkId) =>
                Guid.TryParse(documentId, out var document) && Guid.TryParse(chunkId, out var chunk)
                    ? client.ForwardAsync(context, $"documents/{document}/chunks/{chunk}")
                    : RagClient.WriteProblem(context, 422, "Некорректный идентификатор RAG"));

        group.MapPost("/documents", (HttpContext context, RagClient client, RagAdmin admin) =>
            ForwardWrite(context, client, admin, "documents", upload: true)).WithMetadata(RagProtection.Writes);
        group.MapPost("/documents/{id}/reindex", (HttpContext context, RagClient client, RagAdmin admin, string id) =>
            ForwardDocumentWrite(context, client, admin, id, "/reindex")).WithMetadata(RagProtection.Writes);
        group.MapDelete("/documents/{id}", (HttpContext context, RagClient client, RagAdmin admin, string id) =>
            ForwardDocumentWrite(context, client, admin, id, "")).WithMetadata(RagProtection.Writes);
        group.MapPost("/admin/session", (HttpContext context, RagAdmin admin) => admin.LoginAsync(context))
            .WithMetadata(RagProtection.Login);
        group.MapGet("/admin/session", (HttpContext context, RagAdmin admin) => admin.InspectAsync(context));
        group.MapDelete("/admin/session", (HttpContext context, RagAdmin admin) => admin.LogoutAsync(context));
    }

    private static Task ForwardDocumentWrite(HttpContext context, RagClient client, RagAdmin admin, string id, string suffix) =>
        Guid.TryParse(id, out var guid)
            ? ForwardWrite(context, client, admin, $"documents/{guid}{suffix}", upload: false)
            : RagClient.WriteProblem(context, 422, "Некорректный идентификатор RAG");

    private static async Task ForwardWrite(HttpContext context, RagClient client, RagAdmin admin, string path, bool upload)
    {
        if (admin.WriteToken(context) is not { } token)
        {
            await RagClient.WriteProblem(context, 403, "Подтвердите административную сессию");
            return;
        }
        if (await RagProtection.LimitBody(context, upload ? RagProtection.UploadBytes : 0))
            await client.ForwardAsync(context, path, token, mutation: true);
    }
}
