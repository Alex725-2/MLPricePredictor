using System.Net;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using MLPricePredictor.Api;
using Xunit;

namespace MLPricePredictor.Api.Tests;

[CollectionDefinition("RAG environment", DisableParallelization = true)]
public sealed class RagEnvironmentCollection
{
}

[Collection("RAG environment")]
public sealed class RagAdminTests
{
    private const string Prefix = "/api/v1/rag";
    private const string Origin = "https://localhost";
    private const string CsrfHeader = "X-CSRF-Token";
    private const int UploadLimit = 5 * 1024 * 1024 + 16 * 1024;
    private static readonly string Document = Guid.NewGuid().ToString();
    private static readonly string Job = Guid.NewGuid().ToString();

    [Fact]
    public async Task LoginRejectsUnsupportedJsonCharset()
    {
        using var settings = new EnvironmentScope();
        using var server = CreateServer(_ => throw new InvalidOperationException("Не ожидается пересылка входа"));
        using var client = Client(server);
        using var request = new HttpRequestMessage(HttpMethod.Post, Prefix + "/admin/session")
        {
            Content = new StringContent("{}")
        };
        request.Content.Headers.ContentType = new("application/json") { CharSet = "invalid-charset" };
        request.Headers.Add("Origin", Origin);
        using var response = await client.SendAsync(request);
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, response.StatusCode);
    }

    [Fact]
    public async Task MissingPasswordClosesAdministrationAndKeepsPublicReads()
    {
        using var settings = new EnvironmentScope(enable: false);
        using var server = CreateServer(request =>
        {
            Assert.Equal("/api/v1/documents", request.RequestUri!.AbsolutePath);
            Assert.Null(request.Headers.Authorization);
            return Json(HttpStatusCode.OK, new { total = 0 });
        });
        using var client = Client(server);
        using var documents = await client.GetAsync(Prefix + "/documents");
        Assert.Equal(HttpStatusCode.OK, documents.StatusCode);

        using var admin = await client.GetAsync(Prefix + "/admin/session");
        Assert.Equal(HttpStatusCode.ServiceUnavailable, admin.StatusCode);
        using var mutation = await Send(client, HttpMethod.Delete, "/documents/" + Document);
        Assert.Equal(HttpStatusCode.Forbidden, mutation.StatusCode);
    }

    [Fact]
    public async Task SessionProtectsWritesAndScopesInternalAuthorization()
    {
        using var settings = new EnvironmentScope();
        var upstream = new List<string>();
        using var server = CreateServer(request =>
        {
            var path = request.RequestUri!.AbsolutePath;
            upstream.Add(request.Method.Method + " " + path);
            Assert.False(request.Headers.Contains("Cookie"));
            Assert.False(request.Headers.Contains(CsrfHeader));
            Assert.False(request.Headers.Contains("Origin"));
            if (path.EndsWith("/original", StringComparison.Ordinal))
            {
                Assert.Null(request.Headers.Authorization);
                var attachment = new StringContent("test document");
                attachment.Headers.ContentDisposition = new("attachment") { FileName = "demo.txt" };
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = attachment };
            }
            Assert.Equal("Bearer", request.Headers.Authorization?.Scheme);
            Assert.Equal(settings.InternalToken, request.Headers.Authorization?.Parameter);
            if (request.Method == HttpMethod.Get)
            {
                Assert.Equal("/api/v1/jobs/" + Job, path);
                return Json(HttpStatusCode.OK, new { job_id = Job, status = "succeeded" });
            }
            if (path == "/api/v1/documents")
                Assert.Equal("multipart/form-data", request.Content?.Headers.ContentType?.MediaType);
            else
                Assert.Null(request.Content);

            var response = Json(HttpStatusCode.Accepted, new { job_id = Job, status_url = "/api/v1/jobs/" + Job });
            response.Headers.Location = new Uri("/api/v1/jobs/" + Job, UriKind.Relative);
            return response;
        });
        using var client = Client(server);
        using var anonymous = await Send(client, HttpMethod.Post, $"/documents/{Document}/reindex");
        Assert.Equal(HttpStatusCode.Forbidden, anonymous.StatusCode);
        using var wrongOrigin = await Send(client, HttpMethod.Post, "/admin/session",
            JsonContent.Create(new { password = settings.Password }), origin: "https://unrelated.invalid");
        Assert.Equal(HttpStatusCode.Forbidden, wrongOrigin.StatusCode);
        Assert.Empty(upstream);

        var (cookie, csrf) = await Login(client, settings.Password);
        using var session = await Send(client, HttpMethod.Get, "/admin/session", cookie: cookie, origin: null);
        Assert.Equal(HttpStatusCode.OK, session.StatusCode);
        Assert.True(session.Headers.CacheControl?.NoStore == true);
        Assert.Equal(csrf, (await session.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("csrf_token").GetString());

        using var badCsrf = await Send(client, HttpMethod.Delete, "/documents/" + Document, cookie: cookie, csrf: "invalid");
        Assert.Equal(HttpStatusCode.Forbidden, badCsrf.StatusCode);
        using var crossOrigin = await Send(client, HttpMethod.Delete, "/documents/" + Document,
            cookie: cookie, csrf: csrf, origin: "https://unrelated.invalid");
        Assert.Equal(HttpStatusCode.Forbidden, crossOrigin.StatusCode);
        Assert.Empty(upstream);

        using var multipart = new MultipartFormDataContent();
        multipart.Add(new StringContent("test document"), "file", "demo.txt");
        using var upload = await Send(client, HttpMethod.Post, "/documents", multipart, cookie, csrf);
        await AssertAccepted(upload);
        using var reindex = await Send(client, HttpMethod.Post, $"/documents/{Document}/reindex", cookie: cookie, csrf: csrf);
        await AssertAccepted(reindex);
        using var delete = await Send(client, HttpMethod.Delete, "/documents/" + Document, cookie: cookie, csrf: csrf);
        await AssertAccepted(delete);
        using var job = await Send(client, HttpMethod.Get, "/jobs/" + Job, cookie: cookie, origin: null);
        Assert.Equal(HttpStatusCode.OK, job.StatusCode);
        using var original = await Send(client, HttpMethod.Get, $"/documents/{Document}/original", cookie: cookie, origin: null);
        Assert.Equal(HttpStatusCode.OK, original.StatusCode);
        Assert.Equal("application/octet-stream", original.Content.Headers.ContentType?.MediaType);
        Assert.Equal("attachment", original.Content.Headers.ContentDisposition?.DispositionType);
        Assert.Equal("nosniff", original.Headers.GetValues("X-Content-Type-Options").Single());
        Assert.Equal(5, upstream.Count);

        using var logout = await Send(client, HttpMethod.Delete, "/admin/session", cookie: cookie, csrf: csrf);
        Assert.Equal(HttpStatusCode.NoContent, logout.StatusCode);
        using var staleSession = await Send(client, HttpMethod.Get, "/admin/session", cookie: cookie, origin: null);
        Assert.Equal(HttpStatusCode.Unauthorized, staleSession.StatusCode);
        using var staleWrite = await Send(client, HttpMethod.Delete, "/documents/" + Document, cookie: cookie, csrf: csrf);
        Assert.Equal(HttpStatusCode.Forbidden, staleWrite.StatusCode);
        Assert.Equal(5, upstream.Count);
    }

    [Fact]
    public async Task OversizeMultipartIsRejectedBeforeForwarding()
    {
        using var settings = new EnvironmentScope();
        using var server = CreateServer(_ => throw new InvalidOperationException("Request was forwarded."));
        using var client = Client(server);
        var (cookie, csrf) = await Login(client, settings.Password);
        using var content = new ByteArrayContent(new byte[UploadLimit + 1]);
        content.Headers.ContentType = new("multipart/form-data");
        content.Headers.ContentType.Parameters.Add(new("boundary", "qa"));
        using var response = await Send(client, HttpMethod.Post, "/documents", content, cookie, csrf);
        Assert.Equal(HttpStatusCode.RequestEntityTooLarge, response.StatusCode);
    }

    [Fact]
    public async Task OversizeGenerationIsRejectedBeforeForwarding()
    {
        using var server = CreateServer(_ => throw new InvalidOperationException("Request was forwarded."));
        using var client = Client(server);
        using var content = new ByteArrayContent(new byte[640 * 1024 + 1]);
        content.Headers.ContentType = new("application/json");
        using var response = await Send(client, HttpMethod.Post, "/chat", content);
        Assert.Equal(HttpStatusCode.RequestEntityTooLarge, response.StatusCode);
    }

    [Fact]
    public async Task ChangingPasswordRevokesExistingSession()
    {
        using var settings = new EnvironmentScope();
        using var server = CreateServer(_ => throw new InvalidOperationException("Request was forwarded."));
        using var client = Client(server);
        var (cookie, csrf) = await Login(client, settings.Password);
        Environment.SetEnvironmentVariable("RAG_ADMIN_PASSWORD", Convert.ToHexString(RandomNumberGenerator.GetBytes(24)));

        using var session = await Send(client, HttpMethod.Get, "/admin/session", cookie: cookie, origin: null);
        Assert.Equal(HttpStatusCode.Unauthorized, session.StatusCode);
        using var mutation = await Send(client, HttpMethod.Delete, "/documents/" + Document, cookie: cookie, csrf: csrf);
        Assert.Equal(HttpStatusCode.Forbidden, mutation.StatusCode);
    }

    [Fact]
    public async Task PasswordAttemptsAreRateLimited()
    {
        using var settings = new EnvironmentScope();
        using var server = CreateServer(_ => throw new InvalidOperationException("Request was forwarded."));
        using var client = Client(server);
        for (var attempt = 0; attempt < 12; attempt++)
        {
            using var response = await Send(client, HttpMethod.Post, "/admin/session",
                JsonContent.Create(new { password = Guid.NewGuid().ToString() }));
            if ((int)response.StatusCode == 429)
            {
                Assert.NotNull(response.Headers.RetryAfter);
                return;
            }
            Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
        }
        Assert.Fail("Rate limiting did not reject repeated invalid credentials.");
    }

    private static async Task AssertAccepted(HttpResponseMessage response)
    {
        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        Assert.Equal(Prefix + "/jobs/" + Job, response.Headers.Location?.OriginalString);
        var job = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(Job, job.GetProperty("job_id").GetString());
        Assert.Equal(Prefix + "/jobs/" + Job, job.GetProperty("status_url").GetString());
    }

    private static async Task<(string Cookie, string Csrf)> Login(HttpClient client, string password)
    {
        using var login = await Send(client, HttpMethod.Post, "/admin/session", JsonContent.Create(new { password }));
        Assert.Equal(HttpStatusCode.NoContent, login.StatusCode);
        var cookie = login.Headers.GetValues("Set-Cookie").Single();
        Assert.Contains("httponly", cookie, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("samesite=strict", cookie, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("secure", cookie, StringComparison.OrdinalIgnoreCase);
        Assert.DoesNotContain("domain=", cookie, StringComparison.OrdinalIgnoreCase);
        Assert.True(login.Headers.CacheControl?.NoStore == true);
        return (cookie.Split(';')[0], login.Headers.GetValues(CsrfHeader).Single());
    }

    private static async Task<HttpResponseMessage> Send(HttpClient client, HttpMethod method, string path,
        HttpContent? body = null, string? cookie = null, string? csrf = null, string? origin = Origin)
    {
        using var request = new HttpRequestMessage(method, Prefix + path) { Content = body };
        if (cookie is not null) request.Headers.Add("Cookie", cookie);
        if (csrf is not null) request.Headers.Add(CsrfHeader, csrf);
        if (origin is not null) request.Headers.Add("Origin", origin);
        return await client.SendAsync(request);
    }

    private static HttpResponseMessage Json(HttpStatusCode status, object payload) =>
        new(status) { Content = JsonContent.Create(payload) };

    private static HttpClient Client(WebApplicationFactory<Program> server) => server.CreateClient(
        new WebApplicationFactoryClientOptions { BaseAddress = new Uri(Origin), HandleCookies = false });

    private static WebApplicationFactory<Program> CreateServer(Func<HttpRequestMessage, HttpResponseMessage> send) =>
        new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
        {
            builder.ConfigureAppConfiguration((_, config) =>
                config.AddInMemoryCollection(new Dictionary<string, string?> { ["Rag:PublicOrigin"] = Origin }));
            builder.ConfigureServices(services =>
                services.AddHttpClient<RagClient>().ConfigurePrimaryHttpMessageHandler(() => new Stub(send)));
        });

    private sealed class Stub(Func<HttpRequestMessage, HttpResponseMessage> send) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) =>
            Task.FromResult(send(request));
    }

    private sealed class EnvironmentScope : IDisposable
    {
        private readonly string? oldPassword = Environment.GetEnvironmentVariable("RAG_ADMIN_PASSWORD");
        private readonly string? oldToken = Environment.GetEnvironmentVariable("RAG_INTERNAL_TOKEN");
        public string Password { get; } = Convert.ToHexString(RandomNumberGenerator.GetBytes(24));
        public string InternalToken { get; } = Convert.ToHexString(RandomNumberGenerator.GetBytes(24));

        public EnvironmentScope(bool enable = true)
        {
            Environment.SetEnvironmentVariable("RAG_ADMIN_PASSWORD", enable ? Password : null);
            Environment.SetEnvironmentVariable("RAG_INTERNAL_TOKEN", InternalToken);
        }

        public void Dispose()
        {
            Environment.SetEnvironmentVariable("RAG_ADMIN_PASSWORD", oldPassword);
            Environment.SetEnvironmentVariable("RAG_INTERNAL_TOKEN", oldToken);
        }
    }
}
