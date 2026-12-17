using System.Diagnostics;
using MLPricePredictor.Infrastructure;

public sealed class RequestMiddleware(RequestDelegate next, ILogger<RequestMiddleware> logger)
{
    public async Task InvokeAsync(HttpContext context)
    {
        const string header = "X-Correlation-ID";
        var id = Guid.TryParse(context.Request.Headers[header], out var supplied) ? supplied : Guid.NewGuid();
        context.TraceIdentifier = id.ToString();
        context.Response.Headers[header] = context.TraceIdentifier;
        var start = Stopwatch.GetTimestamp();
        using var scope = logger.BeginScope("CorrelationId {CorrelationId}", id);
        try
        {
            await next(context);
        }
        catch (OperationCanceledException) when (context.RequestAborted.IsCancellationRequested)
        {
            logger.LogInformation("Клиент отменил запрос {CorrelationId}", id);
        }
        catch (Exception ex) when (!context.Response.HasStarted)
        {
            var code = ex is MlException ml ? ml.StatusCode : 500;
            if (context.Request.Path == "/ready" && ex is MlException) code = 503;
            var title = code switch
            {
                422 => "Сервис прогнозирования отклонил данные",
                502 => "Ошибка ответа сервиса прогнозирования",
                503 => "Сервис прогнозирования недоступен",
                504 => "Превышено время ожидания прогноза",
                _ => "Внутренняя ошибка сервиса"
            };
            logger.LogError(ex, "Ошибка запроса {CorrelationId}, код {StatusCode}", id, code);
            await Results.Problem(statusCode: code, title: title,
                extensions: new Dictionary<string, object?> { ["correlation_id"] = id }).ExecuteAsync(context);
        }
        finally
        {
            logger.LogInformation("{Method} {Path} {StatusCode} за {ElapsedMs} мс, запрос {CorrelationId}",
                context.Request.Method, context.Request.Path, context.Response.StatusCode,
                Stopwatch.GetElapsedTime(start).TotalMilliseconds, id);
        }
    }
}
