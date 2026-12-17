from fastapi import APIRouter, Depends

from ..schemas import ModelInfo, Feature
from ..services.model_service import Service
from .health import get_service

router = APIRouter()


@router.get("/models", summary="Загруженные модели")
async def models(service: Service = Depends(get_service)) -> list[ModelInfo]:
    return service.catalog


@router.get("/features", summary="Признаки и справочники")
async def features(service: Service = Depends(get_service)) -> list[Feature]:
    return service.reports.features
