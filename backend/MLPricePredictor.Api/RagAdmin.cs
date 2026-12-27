using System.Net;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.WebUtilities;

namespace MLPricePredictor.Api;

internal sealed class RagAdmin(IWebHostEnvironment environment, IConfiguration configuration)
{
    private const string ApiPath = "/api/v1/rag";
    private static readonly TimeSpan Lifetime = TimeSpan.FromMinutes(15);
    private readonly Dictionary<string, Session> sessions = new(StringComparer.Ordinal);
    private readonly object gate = new();

    private sealed record Session(string Csrf, byte[] PasswordHash, DateTimeOffset Expires);
    private sealed record Login(string? Password);

    public static string? InternalToken()
    {
        var token = Environment.GetEnvironmentVariable("RAG_INTERNAL_TOKEN");
        return token is { Length: >= 32 and <= 512 } && token.All(c => c is >= '!' and <= '~')
            ? token : null;
    }

    private static byte[]? PasswordHash()
    {
        var password = Environment.GetEnvironmentVariable("RAG_ADMIN_PASSWORD");
        return password is { Length: <= 1024 } && !string.IsNullOrWhiteSpace(password)
            ? Hash(password) : null;
    }

    private static byte[] Hash(string value) => SHA256.HashData(Encoding.UTF8.GetBytes(value));
    private static string NewToken() => WebEncoders.Base64UrlEncode(RandomNumberGenerator.GetBytes(32));

    private bool TransportAllowed(HttpContext context) => context.Request.IsHttps ||
        (environment.IsDevelopment() && configuration.GetValue<bool>("Rag:AllowLoopbackHttpAdmin") &&
         context.Connection.RemoteIpAddress is { } address && IPAddress.IsLoopback(address) &&
         context.Request.Host.Host is "localhost" or "127.0.0.1" or "[::1]" or "::1");

    private bool OriginAllowed(HttpContext context, bool required)
    {
        var origin = context.Request.Headers.Origin;
        if (origin.Count == 0)
            return !required;
        if (origin.Count != 1)
            return false;
        if (!context.Request.IsHttps)
            return origin[0] is "http://localhost:5173" or "http://127.0.0.1:5173";

        var expected = configuration["Rag:PublicOrigin"] ?? $"https://{context.Request.Host}";
        return string.Equals(origin[0], expected, StringComparison.OrdinalIgnoreCase);
    }

    private static string CookieName(HttpContext context) => context.Request.IsHttps
        ? "__Secure-rag-admin" : "rag-admin-dev";

    private static CookieOptions Cookie(HttpContext context) => new()
    {
        Path = ApiPath,
        Secure = context.Request.IsHttps,
        HttpOnly = true,
        SameSite = SameSiteMode.Strict,
        MaxAge = Lifetime,
        IsEssential = true
    };

    private Session? Current(HttpContext context, byte[]? password, out string? key)
    {
        key = null;
        if (password is null || !TransportAllowed(context) ||
            !context.Request.Cookies.TryGetValue(CookieName(context), out var token) || token.Length != 43)
            return null;

        key = Convert.ToHexString(Hash(token));
        lock (gate)
        {
            if (!sessions.TryGetValue(key, out var session))
                return null;
            if (session.Expires > DateTimeOffset.UtcNow &&
                CryptographicOperations.FixedTimeEquals(session.PasswordHash, password))
                return session;
            sessions.Remove(key);
            return null;
        }
    }

    public string? ReadToken(HttpContext context) =>
        OriginAllowed(context, required: false) && Current(context, PasswordHash(), out _) is not null
            ? InternalToken() : null;

    public string? WriteToken(HttpContext context) =>
        OriginAllowed(context, required: true) && Current(context, PasswordHash(), out _) is { } session &&
        ValidCsrf(context, session) ? InternalToken() : null;

    private static bool ValidCsrf(HttpContext context, Session session) =>
        context.Request.Headers.TryGetValue("X-CSRF-Token", out var supplied) && supplied.Count == 1 &&
        supplied[0] is { Length: 43 } value &&
        CryptographicOperations.FixedTimeEquals(Hash(value), Hash(session.Csrf));

    public async Task LoginAsync(HttpContext context)
    {
        var response = context.Response;
        response.Headers.CacheControl = "no-store";
        var password = PasswordHash();
        if (password is null || InternalToken() is null)
        {
            await RagClient.WriteProblem(context, 503, "Управление документами недоступно");
            return;
        }
        if (!TransportAllowed(context) || !OriginAllowed(context, required: true))
        {
            await RagClient.WriteProblem(context, 403, "Вход с этого адреса недоступен");
            return;
        }
        if (!context.Request.HasJsonContentType() ||
            !MediaTypeHeaderValue.TryParse(context.Request.ContentType, out var media) ||
            (media.CharSet is { } charset &&
             !string.Equals(charset.Trim('"'), "utf-8", StringComparison.OrdinalIgnoreCase)))
        {
            await RagClient.WriteProblem(context, 415, "Ожидается JSON");
            return;
        }
        if (!await RagProtection.LimitBody(context, RagProtection.LoginBytes))
            return;

        Login? request;
        try
        {
            request = await context.Request.ReadFromJsonAsync<Login>(context.RequestAborted);
        }
        catch (JsonException)
        {
            await RagClient.WriteProblem(context, 422, "Некорректные данные входа");
            return;
        }
        catch (BadHttpRequestException error) when (error.StatusCode == 413)
        {
            await RagClient.WriteProblem(context, 413, "Превышен размер запроса");
            return;
        }

        if (request?.Password is not { Length: > 0 and <= 1024 } supplied ||
            !CryptographicOperations.FixedTimeEquals(Hash(supplied), password))
        {
            await RagClient.WriteProblem(context, 401, "Неверный пароль");
            return;
        }

        var token = NewToken();
        var now = DateTimeOffset.UtcNow;
        var newSession = new Session(NewToken(), password, now + Lifetime);
        Current(context, password, out var previous);
        lock (gate)
        {
            foreach (var key in sessions.Where(item => item.Value.Expires <= now).Select(item => item.Key).ToArray())
                sessions.Remove(key);
            if (previous is not null)
                sessions.Remove(previous);
            if (sessions.Count >= 16)
                sessions.Remove(sessions.MinBy(item => item.Value.Expires).Key);
            sessions.Add(Convert.ToHexString(Hash(token)), newSession);
        }
        response.Cookies.Append(CookieName(context), token, Cookie(context));
        response.Headers["X-CSRF-Token"] = newSession.Csrf;
        response.StatusCode = 204;
    }

    public Task InspectAsync(HttpContext context)
    {
        context.Response.Headers.CacheControl = "no-store";
        var password = PasswordHash();
        if (password is null || InternalToken() is null)
            return RagClient.WriteProblem(context, 503, "Управление документами недоступно");
        if (!OriginAllowed(context, required: false) || Current(context, password, out _) is not { } session)
            return RagClient.WriteProblem(context, 401, "Войдите для управления документами");
        return context.Response.WriteAsJsonAsync(new { csrf_token = session.Csrf }, context.RequestAborted);
    }

    public Task LogoutAsync(HttpContext context)
    {
        context.Response.Headers.CacheControl = "no-store";
        if (!OriginAllowed(context, required: true) ||
            Current(context, PasswordHash(), out var key) is not { } session || !ValidCsrf(context, session))
            return RagClient.WriteProblem(context, 403, "Подтвердите административную сессию");
        lock (gate)
            sessions.Remove(key!);
        context.Response.Cookies.Delete(CookieName(context), Cookie(context));
        context.Response.StatusCode = 204;
        return Task.CompletedTask;
    }
}
