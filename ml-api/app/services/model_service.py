import warnings
from dataclasses import dataclass, field
from threading import Lock
from time import perf_counter
from typing import Any
from uuid import UUID

import numpy as np
import pandas as pd
from sklearn.exceptions import InconsistentVersionWarning

from ml.evaluate_models import FILES, MODELS, PRIMARY, hashes, load_models
from ml.features import FEATURES, CATEGORICAL_FEATURES
from ml.train_catboost import pool, predict
from ..config import ALGORITHMS, INFERENCE_THREADS, log
from ..schemas import BatchResponse, Estimate, ModelInfo, Result, Vehicle
from .report_service import Reports, load_reports


class PredictionError(RuntimeError):
    """Безопасное сообщение для клиента без текста исключения библиотеки."""

    def __init__(self, model_id: str):
        self.model_id = model_id
        super().__init__(f"Модель {ALGORITHMS[model_id][0]} не смогла выполнить прогноз.")


def estimate(name: str, raw: float) -> Estimate:
    valid = raw > 0
    return Estimate(model_id=name, model_name=ALGORITHMS[name][0], raw_prediction_usd=raw,
                    prediction_usd=raw if valid else None, is_primary=name == PRIMARY,
                    is_valid=valid, warning=None if valid else
                    f"{ALGORITHMS[name][0]} — неположительный прогноз непригоден как цена.")


@dataclass
class Service:
    reports: Reports
    models: dict[str, Any]
    catalog: list[ModelInfo]
    lock: Lock = field(default_factory=Lock)

    def infer(self, vehicles: list[Vehicle], request_id: UUID) -> BatchResponse:
        start = perf_counter()
        # Один пакет на процесс. Ожидание блокировки входит во время запроса к моделям.
        with self.lock:
            frame = pd.DataFrame([v.model_dump() for v in vehicles], columns=FEATURES)
            outputs = {}
            for name, model in self.models.items():
                try:
                    if name == PRIMARY:
                        inputs = pool(frame, threads=INFERENCE_THREADS)
                        values = predict(model, inputs, threads=INFERENCE_THREADS)
                    else:
                        values = model.predict(frame)
                    values = np.asarray(values, dtype=float)
                    if values.shape != (len(frame),) or not np.isfinite(values).all():
                        raise ValueError("Некорректный результат")
                except Exception as exc:
                    raise PredictionError(name) from exc
                outputs[name] = values
        results = []
        brands = self.reports.features[FEATURES.index("manufacturer")].categories
        for i, vehicle in enumerate(vehicles):
            predictions = [estimate(name, float(values[i])) for name, values in outputs.items()]
            warnings = [item.warning for item in predictions if item.warning]
            if any(getattr(vehicle, name) == "unknown" for name in CATEGORICAL_FEATURES):
                warnings.append("Часть категорий неизвестна, точность может снизиться.")
            if brands and vehicle.manufacturer not in brands:
                warnings.append("Марка отсутствует в справочнике объявлений.")
            results.append(Result(features=vehicle, predictions=predictions, warnings=warnings))
        elapsed = (perf_counter() - start) * 1000
        log("prediction", request_id=str(request_id), count=len(results), prediction_ms=elapsed)
        return BatchResponse(request_id=request_id, primary_model=PRIMARY, prediction_ms=elapsed,
                             model_version=self.reports.contract["model_version"], results=results)


def startup() -> Service:
    reports = load_reports()
    # Сначала проверяем доверенные локальные файлы, затем десериализуем joblib.
    if any(path.resolve(strict=True).parent != MODELS.resolve() for path in FILES.values()):
        raise ValueError("Недопустимый путь модели")
    if hashes(FILES) != reports.checksums:
        raise ValueError("Нарушена целостность моделей")
    # При несовпадении версии Scikit-learn не объявляем сервис готовым.
    with warnings.catch_warnings():
        warnings.simplefilter("error", InconsistentVersionWarning)
        models, timing = load_models()
    # Ограничиваем параллелизм только в памяти сервиса, без изменения файла.
    forest = models["random_forest"].named_steps["forest"]
    forest.n_jobs = min(forest.n_jobs, INFERENCE_THREADS)
    if models[PRIMARY].tree_count_ != reports.history.tree_count:
        raise ValueError("Несовместимая версия CatBoost")
    catalog = []
    for key, (title, algorithm, purpose) in ALGORITHMS.items():
        version = (reports.contract["model_version"] if key == PRIMARY
                   else "sha256-" + reports.checksums[key][:12])
        catalog.append(ModelInfo(model_id=key, model_name=title, algorithm=algorithm,
                                 version=version, purpose=purpose, is_primary=key == PRIMARY,
                                 available=True, **timing[key]))
        log("model_loaded", model_id=key, **timing[key])
    service = Service(reports, models, catalog)
    example = reports.examples.rows[0]
    control = service.infer([example.features], UUID(int=0))
    for item in control.results[0].predictions:
        np.testing.assert_allclose(item.raw_prediction_usd, getattr(example, item.model_id),
                                   atol=1e-6, rtol=1e-9)
    return service
