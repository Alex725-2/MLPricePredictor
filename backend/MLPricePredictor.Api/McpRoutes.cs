using System.Net;
using System.Net.Http.Headers;

namespace MLPricePredictor.Api;

public static class McpRoutes
{
    private const int BodyLimit = 65536;
    private const string EventStream = "application/x-ndjson";

    public static void MapMcpRoutes(this WebApplication app)
    {
        if (!app.Environment.IsDevelopment() || !app.Configuration.GetValue<bool>("Mcp:Enabled"))
            return;

        var group = app.MapGroup("/api/v1/mcp");
        group.MapGet("/tools", (HttpContext context, IHttpClientFactory clients) =>
            Forward(context, clients, HttpMethod.Get, "tools"));
        group.MapPost("/call", (HttpContext context, IHttpClientFactory clients) =>
            Forward(context, clients, HttpMethod.Post, "call"));
        group.MapPost("/chat", (HttpContext context, IHttpClientFactory clients) =>
            Forward(context, clients, HttpMethod.Post, "chat"));
    }

    public static void AddMcpGateway(this IServiceCollection services, IConfiguration config)
    {
        if (!config.GetValue<bool>("Mcp:Enabled"))
            return;

        var address = new Uri(config["Mcp:GatewayUrl"] ?? "http://127.0.0.1:8765");
        if (!address.IsLoopback || address.Scheme != "http" || address.UserInfo.Length > 0 ||
            address.AbsolutePath != "/" || address.Query.Length > 0 || address.Fragment.Length > 0)
            throw new InvalidOperationException("Mcp:GatewayUrl must be an HTTP loopback origin.");

        services.AddHttpClient("mcp-gateway", client =>
        {
            client.BaseAddress = address;
            client.Timeout = TimeSpan.FromSeconds(665);
        }).ConfigurePrimaryHttpMessageHandler(() => new HttpClientHandler
        {
            AllowAutoRedirect = false,
            UseCookies = false,
            UseProxy = false
        });
    }

    private static async Task Forward(HttpContext context, IHttpClientFactory clients, HttpMethod method, string action)
    {
        var caller = context.Connection.RemoteIpAddress;
        if (caller?.IsIPv4MappedToIPv6 == true)
            caller = caller.MapToIPv4();
        if (caller is null || !IPAddress.IsLoopback(caller))
        {
            await Problem(context, 403, "MCP demonstration is available on loopback only");
            return;
        }

        var cancellation = context.RequestAborted;
        var streaming = action == "chat" && context.Request.GetTypedHeaders().Accept
            .Any(media => media.MediaType.Value == EventStream && media.Quality != 0);
        using var request = new HttpRequestMessage(method, $"/api/v1/mcp/{action}");
        if (streaming)
            request.Headers.Accept.ParseAdd(EventStream);
        try
        {
            if (method == HttpMethod.Post)
            {
                if (!MediaTypeHeaderValue.TryParse(context.Request.ContentType, out var type) ||
                    !string.Equals(type.MediaType, "application/json", StringComparison.OrdinalIgnoreCase))
                {
                    await Problem(context, 415, "Expected application/json");
                    return;
                }
                if (context.Request.ContentLength > BodyLimit)
                {
                    await Problem(context, 413, "Request too large");
                    return;
                }

                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                deadline.CancelAfter(TimeSpan.FromSeconds(5));
                var buffer = new byte[BodyLimit + 1];
                var length = 0;
                while (length < buffer.Length)
                {
                    var bytes = await context.Request.Body.ReadAsync(buffer.AsMemory(length), deadline.Token);
                    if (bytes == 0)
                        break;
                    length += bytes;
                }
                if (length > BodyLimit)
                {
                    await Problem(context, 413, "Request too large");
                    return;
                }
                request.Content = new ByteArrayContent(buffer, 0, length);
                request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
            }

            using var client = clients.CreateClient("mcp-gateway");
            using var responseDeadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
            responseDeadline.CancelAfter(client.Timeout);
            var completion = streaming ? HttpCompletionOption.ResponseHeadersRead : HttpCompletionOption.ResponseContentRead;
            using var response = await client.SendAsync(request, completion, responseDeadline.Token);
            var contentType = response.Content.Headers.ContentType?.MediaType;
            if ((contentType != "application/json" && !(streaming && contentType == EventStream)) ||
                response.StatusCode is >= HttpStatusCode.MultipleChoices and < HttpStatusCode.BadRequest)
            {
                await Problem(context, 502, "Invalid gateway response");
                return;
            }
            context.Response.StatusCode = (int)response.StatusCode;
            context.Response.ContentType = contentType;
            context.Response.Headers.CacheControl = "no-store";
            await response.Content.CopyToAsync(context.Response.Body, responseDeadline.Token);
        }
        catch (OperationCanceledException) when (!cancellation.IsCancellationRequested)
        {
            if (!context.Response.HasStarted)
                await Problem(context, 504, "MCP gateway timed out");
            else
                context.Abort();
        }
        catch (HttpRequestException)
        {
            if (!context.Response.HasStarted)
                await Problem(context, 502, "MCP gateway unavailable");
            else
                context.Abort();
        }
    }

    private static Task Problem(HttpContext context, int status, string detail)
    {
        context.Response.StatusCode = status;
        return context.Response.WriteAsJsonAsync(new { detail });
    }
}
