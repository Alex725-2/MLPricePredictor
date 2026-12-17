using Microsoft.AspNetCore.Mvc;
using MLPricePredictor.Application;
using MLPricePredictor.Infrastructure;

namespace MLPricePredictor.Api.Controllers;

[ApiController]
public sealed class HealthController : ControllerBase
{
    [HttpGet("/health")]
    public ServiceStatus Health() => new("ok");

    [HttpGet("/ready")]
    public async Task<ServiceStatus> Ready([FromServices] MlClient client, CancellationToken token)
    {
        var result = await client.GetAsync<ServiceStatus>("ready", token);
        return result.Status == "ready" ? result : throw new MlException(503);
    }
}
