import json
from dataclasses import dataclass
from typing import Any

from ml.evaluate_models import DOCS, MODELS, PRIMARY, read_report
from ml.features import FEATURES, CATEGORICAL_FEATURES, NUMERIC_FEATURES
from ml.train_catboost import metadata
from ..config import MAX_LENGTH, REQUIRED_FIELDS
from ..schemas import Analytics, Examples, Feature, History, Importance, Metrics


@dataclass
class Reports:
    contract: dict[str, Any]
    checksums: dict[str, str]
    features: list[Feature]
    metrics: Metrics
    analytics: Analytics
    importance: Importance
    history: History
    examples: Examples


def read_metadata() -> dict[str, Any]:
    return json.loads((MODELS / "catboost_metadata.json").read_text(encoding="utf-8"))


def load_reports() -> Reports:
    data = read_report("model_comparison")
    dataset = json.loads((DOCS / "dataset_analytics.json").read_text(encoding="utf-8"))
    contract = read_metadata()
    expected = json.loads(json.dumps(metadata()))
    if (contract != expected or data["contract"] != {**contract, "numeric": NUMERIC_FEATURES}
            or data["primary_model"] != PRIMARY or data["sha256"]["before"] != data["sha256"]["after"]):
        raise ValueError("Несовместимые отчёт и метаданные")
    brands = [item["label"] for item in dataset["manufacturers"]]
    features = [
        Feature(name=name, type=contract["types"][name], required=name in REQUIRED_FIELDS,
                unit=contract["units"].get(name), bounds=contract["inclusive_bounds"].get(name),
                categories=brands if name == "manufacturer" else None,
                max_length=MAX_LENGTH if name in CATEGORICAL_FEATURES else None,
                default=None if name in REQUIRED_FIELDS else contract["missing_category"])
        for name in FEATURES
    ]
    return Reports(
        contract, data["sha256"]["after"], features, Metrics.model_validate(data),
        Analytics(dataset=dataset, test_errors=data["test_errors"],
                  test_actual_vs_predicted=data["test_actual_vs_predicted"], notes=data["notes"]),
        Importance(**data["feature_importance"], explanation=(
            "Лес измеряет снижение неоднородности, CatBoost — изменение прогнозов. "
            "Оценки напрямую не эквивалентны и не доказывают причинность.")),
        History.model_validate(data["catboost_training"]), Examples.model_validate(data["previous_examples"]),
    )
