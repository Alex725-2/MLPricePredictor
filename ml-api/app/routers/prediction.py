from fastapi import APIRouter, Depends, Request

from ..schemas import Batch, BatchResponse, SingleResponse, Vehicle
from ..services.model_service import Service
from .health import get_service

router = APIRouter()


@router.post("/predict", summary="Прогноз цены объявления")
def single(vehicle: Vehicle, request: Request, service: Service = Depends(get_service)) -> SingleResponse:
    batch = service.infer([vehicle], request.state.request_id)
    return SingleResponse(**batch.model_dump(exclude={"results"}), **batch.results[0].model_dump())


@router.post("/predict/batch", summary="Прогноз цен в порядке входного списка")
def batch(data: Batch, request: Request, service: Service = Depends(get_service)) -> BatchResponse:
    return service.infer(data.vehicles, request.state.request_id)
