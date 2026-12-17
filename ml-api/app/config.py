import json
import logging
import os
from typing import Any

from ml.evaluate_models import BASE, PRIMARY
from ml.prepare_data import REQUIRED

VERSION = "1.0.0"
REQUIRED_FIELDS = {"year", "odometer", *REQUIRED}
MAX_LENGTH = 128
MAX_BATCH = 100
INFERENCE_THREADS = int(os.getenv("ML_THREADS", "4"))
if INFERENCE_THREADS < 1:
    raise ValueError("ML_THREADS должен быть положительным целым числом")
ORIGINS = [s.strip() for s in os.getenv("ML_CORS_ORIGINS", "").split(",") if s.strip()]
if "*" in ORIGINS:
    raise ValueError("Укажите конкретные источники CORS")

ALGORITHMS = {
    BASE: ("DummyRegressor", "Медиана", "Базовый прогноз"),
    "linear_regression": ("Linear Regression", "LinearRegression", "Линейное сравнение"),
    "random_forest": ("Random Forest", "RandomForestRegressor", "Сравнение с ансамблем деревьев"),
    PRIMARY: ("CatBoost", "CatBoostRegressor", "Основной прогноз"),
}
LIMITS = ["Цена объявления в США, не гарантия стоимости сделки.",
          "Ошибки на выборке не задают интервал для отдельного автомобиля."]


def log(event: str, level: int = logging.INFO, **fields: Any) -> None:
    logging.getLogger("uvicorn.error").log(
        level, json.dumps({"event": event, **fields}, ensure_ascii=False, allow_nan=False)
    )
