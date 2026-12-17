import hashlib
import json
import platform
from time import perf_counter

import catboost
import joblib
import numpy as np
import pandas as pd
import sklearn

from ml.features import FEATURES, TARGET, CATEGORICAL_FEATURES, NUMERIC_FEATURES
from ml.split_data import RANDOM_STATE
from ml.train_catboost import MODEL, MODELS, pool, predict, read_report, verify_contract, write_json
from ml.train_linear_regression import DATA, DOCS, load_data, metrics

BASE = "dummy_regressor"
PRIMARY = "catboost"
FILES = {name: MODELS / f"{name}.joblib" for name in (BASE, "linear_regression", "random_forest")}
FILES[PRIMARY] = MODEL
BINS = {
    "price": [1000, 5000, 10000, 20000, 40000, 60000, 100000],
    "year": [1990, 2000, 2005, 2010, 2015, 2020, 2027],
    "odometer": [1, 25000, 50000, 100000, 150000, 200000, 300000, 500000],
}
ABS_LIMITS = [1000, 2000, 5000, 10000]
REL_LIMITS = [10, 20, 30, 50]
DELTA_KEYS = ("mae_usd", "rmse_usd", "r2", "mape_percent")


def hashes(files):
    result = {}
    for name, path in files.items():
        with path.open("rb") as stream:
            result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def verify_hashes(before, files):
    after = hashes(files)
    if before != after:
        raise ValueError("Файлы моделей изменились во время оценки")
    return after


def test_metrics(actual, predicted):
    if actual.shape != predicted.shape or not np.isfinite(predicted).all():
        raise ValueError("Неверная форма или неконечные прогнозы")
    return {**metrics(actual, predicted), "mean_signed_error_usd": float((predicted - actual).mean())}


def improvement(reference, current):
    return 100 * (1 - current / reference) if reference else None


def compare(scores):
    mae = {name: data["test"]["mae_usd"] for name, data in scores.items()}
    ranking = sorted(mae, key=mae.get)
    return {
        "test_mae_ranking": ranking,
        "test_leader_matches_primary": ranking[0] == PRIMARY,
        "test_minus_validation": {
            name: {key: data["test"][key] - data["validation"][key] for key in DELTA_KEYS}
            for name, data in scores.items()
        },
        "mae_reduction_vs_dummy_percent": {
            name: improvement(mae[BASE], value) for name, value in mae.items() if name != BASE
        },
        "catboost_mae_reduction_percent": {
            name: improvement(value, mae[PRIMARY]) for name, value in mae.items() if name != PRIMARY
        },
    }


def frequencies(errors, limits):
    cumulative = [int(np.count_nonzero(errors <= limit)) for limit in limits]
    return {
        "upper_bounds_inclusive": limits,
        "cumulative_percent": [100 * n / len(errors) for n in cumulative],
        "histogram_counts": np.diff([0, *cumulative, len(errors)]).tolist(),
    }


def distribution(actual, predicted):
    errors = np.abs(predicted - actual)
    return {
        "absolute_usd": frequencies(errors, ABS_LIMITS),
        "relative_percent": frequencies(errors * 100 / actual, REL_LIMITS),
        "absolute_percentiles_usd": {
            f"p{q}": float(np.percentile(errors, q)) for q in (50, 75, 90, 95, 99)
        },
    }


def groups(frame):
    result = {}
    for name, edges in BINS.items():
        values = frame[name].to_numpy()
        masks = {}
        for low, high in zip(edges, edges[1:]):
            last = high == edges[-1]
            label = f"[{low},{high}" + ("]" if last else ")")
            masks[label] = (values >= low) & ((values <= high) if last else (values < high))
        if not (np.sum(list(masks.values()), axis=0) == 1).all():
            raise ValueError(f"Нарушены границы групп {name}")
        result[name] = masks
    brands = frame["manufacturer"]
    top = brands.value_counts().head(10).index
    result["manufacturer"] = {name: brands.eq(name).to_numpy() for name in top}
    result["manufacturer"]["Прочие"] = ~brands.isin(top).to_numpy()
    return result


def summary(actual, predicted):
    if not len(actual):
        return {"count": 0, "metrics": None}
    error = predicted - actual
    return {"count": len(actual), "metrics": {
        "mean_actual_usd": float(actual.mean()), "mean_predicted_usd": float(predicted.mean()),
        "mae_usd": float(np.abs(error).mean()), "rmse_usd": float(np.sqrt(np.mean(error ** 2))),
        "mape_percent": float(100 * np.mean(np.abs(error) / actual)),
        "mean_signed_error_usd": float(error.mean()),
    }}


def sample(actual, predictions):
    positions = pd.Series(range(len(actual))).sample(n=min(300, len(actual)), random_state=RANDOM_STATE)
    return [{"actual_usd": float(actual[i]), **{k: float(v[i]) for k, v in predictions.items()}}
            for i in positions]


def load_models():
    models, performance = {}, {}
    for name, path in FILES.items():
        start = perf_counter()
        if name == PRIMARY:
            model = catboost.CatBoostRegressor().load_model(str(path))
        else:
            model = joblib.load(path)
        performance[name] = {"load_seconds": perf_counter() - start, "bytes": path.stat().st_size}
        if name == PRIMARY:
            verify_contract(model)
        elif list(model.feature_names_in_) != FEATURES:
            raise ValueError(f"Неверные признаки {name}")
        models[name] = model
    return models, performance


def historical(rows, forest, boost):
    linear = read_report("linear_regression")
    contract = json.loads((MODELS / "catboost_metadata.json").read_text(encoding="utf-8"))
    if (contract != boost["contract"] or contract["features"] != FEATURES
            or contract["categorical"] != CATEGORICAL_FEATURES or contract["target"] != TARGET
            or boost["rows"] != rows):
        raise ValueError("Несовместимые метаданные CatBoost")
    for report in (linear, forest):
        if (report["features"] != FEATURES or report["target"] != TARGET
                or report["rows"] != {key: rows[key] for key in ("train", "validation")}):
            raise ValueError("Контракт или размеры выборок не совпадают")
    sources = {BASE: linear, "linear_regression": linear, "random_forest": forest, PRIMARY: boost}
    scores = {}
    for name, report in sources.items():
        previous = report[name]
        if previous["validation"] != boost["validation_comparison"][name]:
            raise ValueError(f"Расхождение метрик {name}")
        scores[name] = {
            split: {**previous[split], "mean_signed_error_usd": None} if split in previous else None
            for split in ("train", "validation")
        }
    if min(scores, key=lambda k: scores[k]["validation"]["mae_usd"]) != PRIMARY:
        raise ValueError("Предварительный выбор не соответствует отчётам Validation")
    return scores


def evaluate():
    before = hashes(FILES)
    split = read_report("dataset_split")
    rows = {key: value["rows"] for key, value in split["splits"].items()}
    # Общий загрузчик сверяет размеры трёх CSV и все 12 пересечений по отчёту.
    load_data()
    forest, boost = read_report("random_forest"), read_report("catboost")
    scores = historical(rows, forest, boost)
    models, performance = load_models()
    frame = pd.read_csv(DATA / "test.csv", usecols=FEATURES + [TARGET], keep_default_na=False)
    if len(frame) != rows["test"]:
        raise ValueError("Размер Test изменился")
    actual = frame[TARGET].to_numpy(dtype=float)
    masks = groups(frame)
    inputs = frame[FEATURES]
    predictions, analysis = {}, {}
    for name, model in models.items():
        start = perf_counter()
        values = predict(model, pool(inputs)) if name == PRIMARY else model.predict(inputs)
        performance[name]["batch_seconds"] = perf_counter() - start
        scores[name]["test"] = test_metrics(actual, values)
        predictions[name] = values
        analysis[name] = {
            "distribution": distribution(actual, values),
            "groups": {
                field: {label: summary(actual[mask], values[mask]) for label, mask in parts.items()}
                for field, parts in masks.items()
            },
        }
    after = verify_hashes(before, FILES)
    return {
        "schema_version": "1.0.0", "rows": rows, "random_state": RANDOM_STATE,
        "contract": {**boost["contract"], "numeric": NUMERIC_FEATURES},
        "primary_model": PRIMARY, "selection_reason": "Минимальная MAE на Validation до оценки Test",
        "metrics": scores, "comparison": compare(scores), "performance": performance,
        "test_errors": analysis, "bins": BINS,
        "test_actual_vs_predicted": sample(actual, predictions),
        "previous_examples": {"source": "Train и искусственная новая категория, отдельно от Test",
                              "note": boost["examples_note"], "rows": boost["examples"]},
        "feature_importance": {
            "random_forest": {"method": "MeanDecreaseImpurity",
                              "original": forest["feature_importance"]["original"]},
            "catboost": boost["feature_importance"],
        },
        "catboost_training": boost["training"],
        "sha256": {"before": before, "after": after},
        "checks": {"unchanged": True, "finite_predictions": True, "same_test_rows": True,
                   "contracts_verified": True, "csv_roundtrip_verified": split["csv_roundtrip_verified"],
                   "reported_intersection_counts": [list(v.values()) for v in split["intersections"].values()]},
        "versions": {"python": platform.python_version(), **{
            module.__name__: module.__version__ for module in (np, pd, sklearn, joblib, catboost)
        }},
        "notes": [
            "Null означает отсутствие Train у Dummy или средней ошибки со знаком в старых отчётах, пустую группу либо нулевую базу процента.",
            "Ошибка со знаком равна прогнозу минус цена объявления. Цены в USD, пробег в милях.",
            "Гистограмма включает правую границу каждого интервала и отдельный последний столбец выше порога.",
            "В группах включена левая граница, правая только у последней. Приведены 10 самых частых марок Test и остальные.",
            "Время пакета включает подготовку Pool или преобразования Pipeline. Один замер на модель.",
        ],
        "limitations": [
            "Цены объявлений США не подтверждают стоимость продажи. Возможны отрицательные прогнозы.",
            "Случайное групповое разделение не проверяет перенос на будущие периоды.",
            "Test используется для описания качества. Подбор параметров по этим результатам исключён.",
            "Методы важности различны и не доказывают причинность. Малые группы дают нестабильные оценки.",
        ],
    }


if __name__ == "__main__":
    report = evaluate()
    write_json(DOCS / "model_comparison_report.json", report)
    print(report["comparison"])
    print(report["performance"])
