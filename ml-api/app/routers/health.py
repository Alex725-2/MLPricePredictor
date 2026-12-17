from fastapi import APIRouter, HTTPException, Request

from ..schemas import Status
from ..services.model_service import Service

router = APIRouter()


async def get_service(request: Request) -> Service:
    service = request.app.state.service
    if service is None:
        raise HTTPException(503, "Модели не готовы")
    return service


@router.get("/health", summary="Доступность процесса")
async def health() -> Status:
    return Status(status="ok")


@router.get("/ready", summary="Готовность моделей", responses={503: {"description": "Не готов"}})
async def ready(request: Request) -> Status:
    await get_service(request)
    return Status(status="ready")
