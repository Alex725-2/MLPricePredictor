from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationInfo, create_model, field_validator

from ml.features import CATEGORICAL_FEATURES
from ml.prepare_data import YEAR_RANGE, ODOMETER_RANGE
from .config import MAX_BATCH, MAX_LENGTH, REQUIRED_FIELDS, VERSION, LIMITS


class VehicleBase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    year: int = Field(ge=YEAR_RANGE[0], le=YEAR_RANGE[1])
    odometer: float = Field(ge=ODOMETER_RANGE[0], le=ODOMETER_RANGE[1])

    @field_validator(*CATEGORICAL_FEATURES, check_fields=False, mode="before")
    @classmethod
    def normalize(cls, value: Any, info: ValidationInfo) -> str:
        required = info.field_name in REQUIRED_FIELDS
        if value is None and not required:
            return "unknown"
        if not isinstance(value, str) or len(value) > MAX_LENGTH:
            raise ValueError("Некорректная категория")
        text = value.strip().lower()
        if required and not text:
            raise ValueError("Пустое обязательное поле")
        return text or "unknown"


# Список полей для валидации и OpenAPI строится из общего контракта.
Category = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]
Vehicle = create_model("Vehicle", __base__=VehicleBase, **{
    key: (Category, ...) if key in REQUIRED_FIELDS else (Category | None, "unknown")
    for key in CATEGORICAL_FEATURES
})


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vehicles: list[Vehicle] = Field(min_length=1, max_length=MAX_BATCH)


class Estimate(BaseModel):
    model_id: str
    model_name: str
    raw_prediction_usd: FiniteFloat
    prediction_usd: FiniteFloat | None
    is_primary: bool
    is_valid: bool
    warning: str | None


class Result(BaseModel):
    features: Vehicle
    predictions: list[Estimate]
    warnings: list[str]


class Envelope(BaseModel):
    request_id: UUID
    api_version: str = VERSION
    model_version: str
    currency: str = "USD"
    primary_model: str
    prediction_ms: FiniteFloat
    limitations: list[str] = LIMITS


class SingleResponse(Envelope, Result):
    pass


class BatchResponse(Envelope):
    results: list[Result]


class Status(BaseModel):
    status: str


class ModelInfo(BaseModel):
    model_id: str
    model_name: str
    version: str
    algorithm: str
    purpose: str
    is_primary: bool
    available: bool
    bytes: int
    load_seconds: float


class Feature(BaseModel):
    name: str
    type: str
    required: bool
    unit: str | None
    bounds: list[int] | None
    categories: list[str] | None
    max_length: int | None
    default: str | None


class Metrics(BaseModel):
    primary_model: str
    selection_reason: str
    rows: dict[str, int]
    metrics: dict[str, dict[str, dict[str, float | int | None] | None]]
    comparison: dict[str, Any]


class Analytics(BaseModel):
    dataset: dict[str, Any]
    test_errors: dict[str, Any]
    test_actual_vs_predicted: list[dict[str, float]]
    notes: list[str]


class Importance(BaseModel):
    random_forest: dict[str, Any]
    catboost: dict[str, Any]
    explanation: str


class History(BaseModel):
    model_config = ConfigDict(extra="allow")
    history: dict[str, dict[str, list[float]]]
    best_iteration: int
    iterations_run: int
    tree_count: int
    stop_reason: str
    fit_params: dict[str, Any]


class Example(BaseModel):
    features: Vehicle
    unknown_model: bool
    dummy_regressor: FiniteFloat
    linear_regression: FiniteFloat
    random_forest: FiniteFloat
    catboost: FiniteFloat


class Examples(BaseModel):
    source: str
    note: str
    rows: list[Example] = Field(min_length=6, max_length=6)
