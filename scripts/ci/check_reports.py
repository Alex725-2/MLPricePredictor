"""Проверка версионируемых данных без доступа к обученным моделям и CSV."""
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.features import FEATURES, CATEGORICAL_FEATURES, NUMERIC_FEATURES, SERVICE_COLUMNS, TARGET
from ml.train_catboost import metadata


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    json.dumps(data, allow_nan=False)
    check(isinstance(data, dict) and data, path.name)
    return data


def main():
    docs = {p.stem: read(p) for p in (ROOT / "docs").glob("*.json")}
    report = docs["model_comparison_report"]
    contract = json.loads(json.dumps(metadata()))
    check(len(FEATURES) == len(set(FEATURES)) == 13 and FEATURES == NUMERIC_FEATURES + CATEGORICAL_FEATURES
          and not set(FEATURES).intersection([TARGET, *SERVICE_COLUMNS]), "Контракт признаков")
    check(report["contract"] == {**contract, "numeric": NUMERIC_FEATURES}
          and docs["catboost_report"]["contract"] == contract, "Контракт CatBoost")
    for key in ("linear_regression", "random_forest"):
        check(docs[key + "_report"]["features"] == FEATURES, key)
    rows = sum(report["rows"].values())
    check(rows == docs["dataset_analytics"]["total_rows"] == docs["dataset_split_report"]["total_rows"]
          == docs["data_quality_report"]["final_rows"], "Размеры выборок")
    examples = report["previous_examples"]["rows"]
    check(len(examples) == 6 and all(set(e["features"]) == set(FEATURES) for e in examples),
          "Примеры прогнозирования")
    manifest = read(ROOT / "deploy/models.json")
    files = {f["name"]: f for f in manifest["files"]}
    check(manifest["model_version"] == contract["model_version"], "Версия модели")
    models = {"dummy_regressor": "dummy_regressor.joblib", "linear_regression": "linear_regression.joblib",
              "random_forest": "random_forest.joblib", "catboost": "car_price_model.cbm"}
    check(len(manifest["files"]) == 5 and set(files) == {*models.values(), "catboost_metadata.json"},
          "Комплект файлов")
    for name, f in files.items():
        check(f["path"] == "models/" + name and type(f["bytes"]) is int and f["bytes"] > 0
              and re.fullmatch("[0-9a-f]{64}", f["sha256"]) and f["purpose"].strip(), name)
    for key, name in models.items():
        check(files[name]["bytes"] == report["performance"][key]["bytes"]
              and files[name]["sha256"] == report["sha256"]["before"][key] == report["sha256"]["after"][key]
              and all(math.isfinite(e[key]) for e in examples), name)
    print(f"Проверено отчётов: {len(docs)}, признаков: {len(FEATURES)}, записей манифеста: {len(files)}")


if __name__ == "__main__":
    main()
