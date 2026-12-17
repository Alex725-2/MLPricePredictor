using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Mvc;
using MLPricePredictor.Application;
using MLPricePredictor.Infrastructure;

var builder = WebApplication.CreateBuilder(args);
builder.Logging.ClearProviders();
builder.Logging.AddJsonConsole(options =>
{
    options.IncludeScopes = true;
    options.UseUtcTimestamp = true;
    options.TimestampFormat = "O";
});
var config = builder.Configuration;
var address = new Uri(config["FastApi:BaseUrl"]!, UriKind.Absolute);
var timeout = config.GetValue<int>("FastApi:TimeoutSeconds");
var capacity = config.GetValue<int>("History:Capacity");
if (timeout <= 0 || capacity <= 0 || address.Scheme is not ("http" or "https"))
    throw new InvalidOperationException("Проверьте конфигурацию сервиса и истории.");

builder.Services.AddControllers().AddJsonOptions(options =>
{
    options.JsonSerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower;
    options.JsonSerializerOptions.PropertyNameCaseInsensitive = false;
    options.JsonSerializerOptions.NumberHandling = JsonNumberHandling.Strict;
}).ConfigureApiBehaviorOptions(options =>
{
    options.InvalidModelStateResponseFactory = context =>
    {
        var fields = context.ModelState.Where(p => p.Value?.Errors.Count > 0)
            .ToDictionary(p => p.Key, _ => new[] { "Проверьте тип и допустимое значение поля." });
        var problem = new ValidationProblemDetails(fields)
        {
            Title = "Некорректные данные запроса", Status = 422,
            Extensions = { ["correlation_id"] = context.HttpContext.TraceIdentifier }
        };
        return new UnprocessableEntityObjectResult(problem) { ContentTypes = { "application/problem+json" } };
    };
});
builder.Services.AddProblemDetails(options => options.CustomizeProblemDetails = ctx =>
    ctx.ProblemDetails.Extensions["correlation_id"] = ctx.HttpContext.TraceIdentifier);
builder.Services.AddSwaggerGen();
builder.Services.AddCors(options => options.AddDefaultPolicy(policy =>
    policy.WithOrigins("http://localhost:5173").WithMethods("GET", "POST")
        .WithHeaders("Content-Type", "X-Correlation-ID").WithExposedHeaders("X-Correlation-ID")));
builder.Services.AddSingleton<IPredictionHistoryRepository>(new MemoryHistory(capacity));
builder.Services.AddHttpContextAccessor();
builder.Services.AddHttpClient<MlClient>((services, client) =>
{
    client.BaseAddress = address;
    client.Timeout = TimeSpan.FromSeconds(timeout);
    var context = services.GetRequiredService<IHttpContextAccessor>().HttpContext;
    if (context != null) client.DefaultRequestHeaders.Add("X-Correlation-ID", context.TraceIdentifier);
}).ConfigurePrimaryHttpMessageHandler(() => new HttpClientHandler
{
    AllowAutoRedirect = false, UseCookies = false
});

var app = builder.Build();
app.UseMiddleware<RequestMiddleware>();
app.UseStatusCodePages();
app.UseCors();
if (app.Environment.IsDevelopment() || config.GetValue<bool>("Swagger:Enabled"))
{
    app.UseSwagger();
    app.UseSwaggerUI();
}
app.MapControllers();
app.Run();

public partial class Program { }
