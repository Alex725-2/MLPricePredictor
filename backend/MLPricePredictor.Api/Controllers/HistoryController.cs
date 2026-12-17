using System.ComponentModel.DataAnnotations;
using Microsoft.AspNetCore.Mvc;
using MLPricePredictor.Application;

namespace MLPricePredictor.Api.Controllers;

[ApiController, Route("api/v1/history")]
public sealed class HistoryController(IPredictionHistoryRepository history) : ControllerBase
{
    [HttpGet]
    public Task<HistoryPage> List(CancellationToken token, [FromQuery, Range(1, int.MaxValue)] int page = 1,
        [FromQuery(Name = "page_size"), Range(1, 100)] int pageSize = 20) =>
        history.ListAsync(page, pageSize, token);

    [HttpGet("{id:guid}")]
    public async Task<ActionResult<HistoryItem>> Find(Guid id, CancellationToken token)
    {
        var item = await history.FindAsync(id, token);
        return item is null ? Problem(statusCode: 404, title: "Запись не найдена") : item;
    }
}
