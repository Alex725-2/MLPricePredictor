from fastapi import APIRouter, Depends

from ..schemas import Analytics, Examples, History, Importance, Metrics
from ..services.model_service import Service
from .health import get_service

router = APIRouter()


@router.get("/analytics", summary="Данные объявлений и распределения ошибок")
def analytics(service: Service = Depends(get_service)) -> Analytics:
    return service.reports.analytics


@router.get("/metrics", summary="Сравнение моделей")
def metrics(service: Service = Depends(get_service)) -> Metrics:
    return service.reports.metrics


@router.get("/feature-importance", summary="Важность признаков")
def importance(service: Service = Depends(get_service)) -> Importance:
    return service.reports.importance


@router.get("/training-history", summary="История обучения CatBoost")
def history(service: Service = Depends(get_service)) -> History:
    return service.reports.history


@router.get("/examples", summary="Демонстрационные прогнозы")
def examples(service: Service = Depends(get_service)) -> Examples:
    return service.reports.examples
