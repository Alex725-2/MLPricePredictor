import asyncio
import json
import logging
import os
from time import perf_counter
from typing import Annotated, Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StringConstraints
from starlette.requests import Request
from starlette.responses import JSONResponse

from .http_limits import BodyLimit

log = logging.getLogger("uvicorn.error.mcp_demo.server")
mcp = FastMCP("MLPricePredictor", host="127.0.0.1", port=8010, json_response=True)
ML_URL = os.getenv("ML_API_URL", "http://127.0.0.1:8000")
RAG_URL = os.getenv("RAG_API_URL", "http://127.0.0.1:8001")
slots = asyncio.Semaphore(4)

Category = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Year = Annotated[int, Field(strict=True, ge=1990, le=2027)]
Mileage = Annotated[float, Field(strict=True, ge=1, le=500000)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


async def upstream(service: str, url: str, *, payload: dict | None = None,
                   deadline: int = 15, headers: dict | None = None) -> dict[str, Any]:
    start = perf_counter()
    status = "failed"
    try:
        async with asyncio.timeout(deadline), slots:
            async with httpx.AsyncClient(timeout=deadline, trust_env=False) as client:
                async with client.stream("GET" if payload is None else "POST", url,
                                         json=payload, headers=headers) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            raise ToolError(f"{service}: response too large")
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError
            status = "ok"
            return data
    except (TimeoutError, httpx.TimeoutException):
        raise ToolError(f"{service}: request timed out") from None
    except httpx.HTTPStatusError as exc:
        raise ToolError(f"{service}: HTTP {exc.response.status_code}") from None
    except httpx.RequestError:
        raise ToolError(f"{service}: unavailable") from None
    except ValueError:
        raise ToolError(f"{service}: invalid response") from None
    finally:
        log.info("upstream=%s status=%s elapsed_ms=%.0f", service, status, (perf_counter() - start) * 1000)


@mcp.tool()
async def predict_car_price(year: Year, odometer: Mileage, manufacturer: Category, model: Category,
                            condition: Category = "unknown", cylinders: Category = "unknown",
                            fuel: Category = "unknown", transmission: Category = "unknown",
                            drive: Category = "unknown", type: Category = "unknown",
                            paint_color: Category = "unknown", title_status: Category = "unknown",
                            state: Category = "unknown") -> dict[str, Any]:
    """Estimate US used-car listing prices in USD. Requires manufacturer, model, year and odometer in miles."""
    return await upstream("ML API", ML_URL + "/api/v1/predict", payload=locals())


async def metrics_report() -> dict[str, Any]:
    return await upstream("ML API", ML_URL + "/api/v1/metrics")


@mcp.tool()
async def get_model_metrics() -> dict[str, Any]:
    """Read published training, validation and test metrics, including MAE, RMSE and R²."""
    report = await metrics_report()
    return {key: report[key] for key in ("primary_model", "selection_reason", "rows", "metrics")}


@mcp.tool()
async def compare_models() -> dict[str, Any]:
    """Compare trained models using the project's published comparison and primary model selection."""
    report = await metrics_report()
    return {
        "primary_model": report["primary_model"],
        "selection_reason": report["selection_reason"],
        "comparison": report["comparison"],
        "test_metrics": {name: splits.get("test") for name, splits in report["metrics"].items()},
    }


@mcp.tool()
async def get_dataset_statistics() -> dict[str, Any]:
    """Read aggregate statistics and distributions for the project's used-car dataset."""
    report = await upstream("ML API", ML_URL + "/api/v1/analytics")
    return {"dataset": report["dataset"]}


@mcp.tool()
async def search_knowledge(question: Question, language: Literal["ru", "en"] | None = None) -> dict[str, Any]:
    """Find relevant knowledge-base fragments with document, chunk, and source metadata."""
    report = await upstream("RagService", RAG_URL + "/api/v1/diagnostics/query",
                            payload={"question": question, "language": language}, deadline=160,
                            headers={"X-Rag-Link-Base": "/api/v1/rag"})
    return {"fragments": report["fragments"][:5], "sources": report["result"]["sources"][:5],
            "status": report["result"]["status"]}


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


app = BodyLimit(mcp.streamable_http_app())
