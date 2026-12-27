using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;

namespace MLPricePredictor.Api;

public sealed class RagClient(HttpClient client)
{
    public async Task ForwardAsync(HttpContext context, string path, string? internalToken = null, bool mutation = false)
    {
        using var request = new HttpRequestMessage(new HttpMethod(context.Request.Method),
            "/api/v1/" + path + QueryString.Create(context.Request.Query).ToUriComponent());
        request.Headers.Add("X-Correlation-ID", context.TraceIdentifier);
        request.Headers.Add("X-Rag-Link-Base", "/api/v1/rag");
        if (internalToken is not null)
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", internalToken);

        if (HttpMethods.IsPost(context.Request.Method))
        {
            if (mutation && path == "documents")
            {
                if (!MediaTypeHeaderValue.TryParse(context.Request.ContentType, out var media) ||
                    !string.Equals(media.MediaType, "multipart/form-data", StringComparison.OrdinalIgnoreCase))
                {
                    await WriteProblem(context, 415, "Ожидается multipart/form-data");
                    return;
                }
                request.Content = new ForwardedBody(context.Request);
            }
            else if (!mutation)
            {
                if (!context.Request.HasJsonContentType())
                {
                    await WriteProblem(context, 415, "Ожидается JSON");
                    return;
                }
                // Обёртка оставляет поток запроса во владении ASP.NET Core.
                request.Content = new ForwardedBody(context.Request);
            }
        }

        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted);
        deadline.CancelAfter(client.Timeout);
        try
        {
            using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead,
                deadline.Token);
            var code = (int)response.StatusCode;
            if (response.StatusCode == HttpStatusCode.OK)
            {
                if (mutation)
                {
                    await WriteProblem(context, 502, "Ожидается принятое задание RagService");
                    return;
                }
                await ForwardSuccess(context, path, response.Content, deadline.Token);
                return;
            }
            if (response.StatusCode == HttpStatusCode.Accepted && mutation)
            {
                await ForwardJob(context, response.Content, deadline.Token);
                return;
            }

            var title = code switch
            {
                404 => "Объект RAG не найден",
                408 => "Превышено время чтения файла",
                409 => "Конфликт запроса RAG",
                413 => "Превышен размер запроса",
                415 => "Неподдерживаемый тип данных",
                422 => "Некорректные данные запроса RAG",
                429 => "Превышена квота RAG",
                403 when internalToken is not null => "Операция RagService недоступна с текущими учётными данными",
                501 => "Операция RAG ещё недоступна",
                503 => "RagService недоступен",
                504 => "Превышено время ожидания RagService",
                _ => null
            };
            if (code == 429 && response.Headers.RetryAfter is { } retryAfter)
                context.Response.Headers.RetryAfter = retryAfter.ToString();
            await WriteProblem(context, title is null ? 502 : code, title ?? "Ошибка ответа RagService");
        }
        catch (OperationCanceledException) when (!context.RequestAborted.IsCancellationRequested)
        {
            await FailForwarding(context, 504, "Превышено время ожидания RagService");
        }
        catch (Exception error) when (IsBodyTooLarge(error))
        {
            await FailForwarding(context, 413, "Превышен размер запроса");
        }
        catch (HttpRequestException)
        {
            context.RequestAborted.ThrowIfCancellationRequested();
            await FailForwarding(context, 503, "RagService недоступен");
        }
        catch (IOException)
        {
            context.RequestAborted.ThrowIfCancellationRequested();
            await FailForwarding(context, 502, "Не удалось прочитать ответ RagService");
        }
    }

    private static bool IsBodyTooLarge(Exception? error)
    {
        while (error is not null)
        {
            if (error is BadHttpRequestException { StatusCode: 413 })
                return true;
            error = error.InnerException;
        }
        return false;
    }

    private static async Task ForwardJob(HttpContext context, HttpContent content, CancellationToken token)
    {
        if (!string.Equals(content.Headers.ContentType?.MediaType, "application/json",
            StringComparison.OrdinalIgnoreCase))
        {
            await WriteProblem(context, 502, "Ожидается JSON задания RagService");
            return;
        }
        try
        {
            using var stream = await content.ReadAsStreamAsync(token);
            using var body = await JsonDocument.ParseAsync(stream, cancellationToken: token);
            if (body.RootElement.ValueKind == JsonValueKind.Object &&
                body.RootElement.TryGetProperty("job_id", out var job) && job.ValueKind == JsonValueKind.String &&
                job.TryGetGuid(out var jobId))
            {
                var location = $"/api/v1/rag/jobs/{jobId}";
                context.Response.StatusCode = 202;
                context.Response.Headers.CacheControl = "no-store";
                context.Response.Headers.Location = location;
                await context.Response.WriteAsJsonAsync(new { job_id = jobId, status_url = location }, token);
                return;
            }
        }
        catch (JsonException)
        {
            await WriteProblem(context, 502, "Некорректный JSON задания RagService");
            return;
        }
        await WriteProblem(context, 502, "Некорректное задание RagService");
    }

    private static async Task ForwardSuccess(HttpContext context, string path, HttpContent content,
        CancellationToken token)
    {
        context.Response.Headers.CacheControl = "no-store";
        if (path.EndsWith("/original", StringComparison.Ordinal))
        {
            if (content.Headers.ContentDisposition is not { DispositionType: "attachment" } disposition)
            {
                await WriteProblem(context, 502, "Ожидается вложение RagService");
                return;
            }

            context.Response.ContentType = "application/octet-stream";
            context.Response.Headers.ContentDisposition = disposition.ToString();
            context.Response.Headers.XContentTypeOptions = "nosniff";
            await content.CopyToAsync(context.Response.Body, token);
            return;
        }

        if (!string.Equals(content.Headers.ContentType?.MediaType, "application/json",
            StringComparison.OrdinalIgnoreCase))
        {
            await WriteProblem(context, 502, "Ожидается JSON от RagService");
            return;
        }

        try
        {
            using var stream = await content.ReadAsStreamAsync(token);
            using var body = await JsonDocument.ParseAsync(stream, cancellationToken: token);
            if (body.RootElement.ValueKind != JsonValueKind.Object)
            {
                await WriteProblem(context, 502, "Ожидается объект JSON от RagService");
                return;
            }

            await context.Response.WriteAsJsonAsync(body.RootElement, token);
        }
        catch (JsonException)
        {
            await WriteProblem(context, 502, "Некорректный JSON от RagService");
        }
    }

    private static Task FailForwarding(HttpContext context, int status, string title)
    {
        if (!context.Response.HasStarted)
        {
            context.Response.Headers.Remove("Content-Disposition");
            return WriteProblem(context, status, title);
        }

        context.Abort();
        return Task.CompletedTask;
    }

    internal static Task WriteProblem(HttpContext context, int status, string title)
    {
        context.Response.Headers.CacheControl = "no-store";
        return Results.Problem(statusCode: status, title: title,
            extensions: new Dictionary<string, object?> { ["correlation_id"] = context.TraceIdentifier })
            .ExecuteAsync(context);
    }

    private sealed class ForwardedBody : HttpContent
    {
        private readonly HttpRequest source;

        public ForwardedBody(HttpRequest source)
        {
            this.source = source;
            Headers.TryAddWithoutValidation("Content-Type", source.ContentType);
        }

        protected override Task SerializeToStreamAsync(Stream stream, TransportContext? context) =>
            SerializeToStreamAsync(stream, context, source.HttpContext.RequestAborted);

        protected override Task SerializeToStreamAsync(Stream stream, TransportContext? context,
            CancellationToken cancellationToken) =>
            source.Body.CopyToAsync(stream, cancellationToken);

        protected override bool TryComputeLength(out long length)
        {
            length = source.ContentLength.GetValueOrDefault();
            return source.ContentLength.HasValue;
        }
    }
}
