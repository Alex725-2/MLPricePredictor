import argparse
import json
import platform
from time import perf_counter

import catboost
import joblib
import numpy as np
import pandas as pd
import sklearn
from catboost import CatBoostRegressor, Pool

from ml.features import CATEGORICAL_FEATURES, FEATURES, NUMERIC_FEATURES, TARGET
from ml.prepare_data import YEAR_RANGE, ODOMETER_RANGE
from ml.split_data import RANDOM_STATE
from ml.train_linear_regression import DOCS, ROOT, load_data, metrics

MODELS = ROOT / "models"
MODEL = MODELS / "car_price_model.cbm"
CHECKPOINT = MODELS / "catboost_history.joblib"
THREADS = 4
PARAMS = dict(
    iterations=1000, depth=6, learning_rate=0.1, loss_function="RMSE",
    eval_metric="MAE", random_seed=RANDOM_STATE, thread_count=THREADS,
    task_type="CPU", l2_leaf_reg=3, allow_writing_files=False, verbose=50,
    counter_calc_method="SkipTest",
)
FIT = dict(use_best_model=True, early_stopping_rounds=100)


def prepare(frame):
    data = frame[FEATURES].copy()
    for name in CATEGORICAL_FEATURES:
        values = data[name].astype("string").str.strip().str.lower()
        data[name] = values.replace("", pd.NA).fillna("unknown").astype(object)
    for name in NUMERIC_FEATURES:
        data[name] = pd.to_numeric(data[name], errors="raise")
    return data


def pool(frame, labeled=False, *, threads=THREADS):
    return Pool(prepare(frame), label=frame[TARGET] if labeled else None,
                cat_features=CATEGORICAL_FEATURES, feature_names=FEATURES, thread_count=threads)


def metadata():
    return {
        "model_version": "1.0.0", "catboost_version": catboost.__version__,
        "features": FEATURES, "categorical": CATEGORICAL_FEATURES, "target": TARGET,
        "types": {"year": "integer", "odometer": "number",
                  **dict.fromkeys(CATEGORICAL_FEATURES, "string")},
        "units": {"price": "USD", "odometer": "miles"},
        "inclusive_bounds": {"year": YEAR_RANGE, "odometer": ODOMETER_RANGE},
        "missing_category": "unknown",
        "normalization": [
            "Числа конечные, без масштабирования. Проверять включительные границы и целый год.",
            "Категории привести к строкам, убрать крайние пробелы, привести к нижнему регистру.",
            "Пропуски и пустые строки заменить на unknown. Новые значения сохранить.",
            "Передать признаки в порядке features. Прогноз не ограничивать.",
        ],
    }


def predict(model, data, *, threads=THREADS):
    return model.predict(data, thread_count=threads)


def fit(train, validation, params=PARAMS):
    model = CatBoostRegressor(**params)
    start = perf_counter()
    model.fit(train, eval_set=validation, **FIT)
    elapsed = perf_counter() - start
    history = model.get_evals_result()
    count = len(history["validation"]["MAE"])
    best = model.get_best_iteration()
    return model, {
        "params": params, "fit_params": FIT, "fit_seconds": elapsed,
        "max_iterations": params["iterations"], "iterations_run": count,
        "best_iteration": best, "tree_count": model.tree_count_,
        "stop_reason": "early_stopping" if count < params["iterations"] else "iteration_limit",
        "best_validation_mae": history["validation"]["MAE"][best], "history": history,
    }


def verify_contract(model):
    indices = [FEATURES.index(name) for name in CATEGORICAL_FEATURES]
    if model.feature_names_ != FEATURES or model.get_cat_feature_indices() != indices:
        raise ValueError("Нарушен порядок или тип признаков")


def importance(model, forest):
    verify_contract(model)
    values = model.get_feature_importance(type="PredictionValuesChange", thread_count=THREADS)
    scores = dict(zip(FEATURES, values, strict=True))
    total = sum(values)
    ranking = sorted(forest, key=forest.get, reverse=True)
    return [
        {"feature": name, "rank": rank, "raw": value,
         "percent": 100 * value / total if total else 0.0,
         "forest_percent": forest[name] * 100, "forest_rank": ranking.index(name) + 1}
        for rank, (name, value) in enumerate(
            sorted(scores.items(), key=lambda item: -item[1]), 1)
    ]


def write_json(path, data):
    def convert(value):
        if isinstance(value, np.ndarray):
            return value.tolist()
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError(type(value).__name__)

    content = json.dumps(data, default=convert, ensure_ascii=False, allow_nan=False, indent=2)
    path.write_text(content + "\n", encoding="utf-8")


def read_report(name):
    return json.loads((DOCS / f"{name}_report.json").read_text(encoding="utf-8"))


def references(rows):
    linear = read_report("linear_regression")
    forest = read_report("random_forest")
    for report in (linear, forest):
        if report["features"] != FEATURES or report["rows"] != rows:
            raise ValueError("Контракт или размеры выборок изменились")
    examples = forest["examples"]
    demo = pd.DataFrame([row["features"] for row in examples])[FEATURES]
    if demo.to_dict("records") != [row["features"] for row in linear["examples"]]:
        raise ValueError("Демонстрационные автомобили различаются")
    scores = {}
    predictions = {}
    for name in ("dummy_regressor", "linear_regression", "random_forest"):
        source = forest if name == "random_forest" else linear
        scores[name] = source[name]["validation"]
        predictions[name] = joblib.load(MODELS / f"{name}.joblib").predict(demo)
        np.testing.assert_allclose(predictions[name], [row[name] for row in examples])
    np.testing.assert_allclose(predictions["linear_regression"],
                               [row["prediction_usd"] for row in linear["examples"]])
    return demo, predictions, scores, forest


def save_training(pools, demo):
    model, training = fit(**pools)
    verify_contract(model)
    start = perf_counter()
    model.save_model(str(MODEL))
    training["save_seconds"] = perf_counter() - start
    # Независимая от JSON копия истории и эталонных прогнозов до загрузки.
    joblib.dump((training, predict(model, pools["validation"]), predict(model, pool(demo))),
                CHECKPOINT)


def evaluate(model, frames, pools):
    scores, times, predictions = {}, {}, {}
    for name, data in pools.items():
        start = perf_counter()
        predictions[name] = predict(model, data)
        times[name] = perf_counter() - start
        scores[name] = metrics(frames[name][TARGET], predictions[name])
    return scores, times, predictions["validation"]


def build_report(frames, pools, refs):
    rows = {name: len(frame) for name, frame in frames.items()}
    demo, predictions, previous, forest = refs
    unknown = [row["features"]["model"] for row in forest["examples"] if row["unknown_model"]]
    if not unknown or frames["train"]["model"].isin(unknown).any():
        raise ValueError("Для проверки нужна новая категория модели автомобиля")
    training, expected, demo_expected = joblib.load(CHECKPOINT)
    start = perf_counter()
    model = CatBoostRegressor().load_model(str(MODEL))
    load_seconds = perf_counter() - start
    verify_contract(model)
    if model.tree_count_ != training["tree_count"]:
        raise ValueError("Число деревьев в CBM не совпадает с историей")
    scores, times, validation = evaluate(model, frames, pools)
    np.testing.assert_allclose(validation, expected, rtol=1e-12)
    predictions["catboost"] = predict(model, pool(demo))
    np.testing.assert_allclose(predictions["catboost"], demo_expected, rtol=1e-12)
    for i, value in enumerate(demo_expected):
        np.testing.assert_allclose(predict(model, pool(demo.iloc[[i]])), value, rtol=1e-12)
    examples = [
        {"features": row["features"], "unknown_model": row["unknown_model"],
         **{key: values[i] for key, values in predictions.items()}}
        for i, row in enumerate(forest["examples"])
    ]
    current = scores["validation"]
    warnings = []
    for name in ("train", "validation"):
        if scores[name]["negative_count"]:
            warnings.append(f"{name} — отрицательных прогнозов {scores[name]['negative_count']}")
    return {
        "rows": {**rows, "test": read_report("dataset_split")["splits"]["test"]["rows"]},
        "test_used_for_evaluation": False, "contract": metadata(),
        "preprocessing": "Встроенные категории CatBoost. Статистики только по Train, Counter в режиме SkipTest.",
        "training": training, "catboost": scores, "predict_seconds": times,
        "validation_comparison": {**previous, "catboost": current},
        "mae_improvement_percent": {
            name: 100 * (1 - current["mae_usd"] / base["mae_usd"])
            for name, base in previous.items()
        },
        "validation_minus_train": {k: v - scores["train"][k] for k, v in current.items()},
        "feature_importance": {
            "method": "PredictionValuesChange",
            "ranking": importance(model, forest["feature_importance"]["original"]),
        },
        "versions": {"python": platform.python_version(), **{
            lib.__name__: lib.__version__ for lib in (catboost, pd, np, sklearn, joblib)
        }},
        "serialization": {
            "bytes": MODEL.stat().st_size, "load_seconds": load_seconds,
            "validation_max_abs_diff": np.max(np.abs(validation - expected)),
            "order_and_categories_verified": True, "single_and_batch_verified": True,
            "unknown_verified": True,
            "previous_predictions_verified": True,
        },
        "examples": examples, "examples_note": forest["examples_note"],
        "warnings": warnings,
        "limitations": [
            "Validation участвует в выборе числа деревьев. Test отложен.",
            "Прогноз может быть отрицательным. Качество на новых категориях не гарантировано.",
            "PredictionValuesChange и снижение неоднородности в лесу не эквивалентны и не доказывают причинность.",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-only", action="store_true", help="Восстановить отчёт без обучения")
    args = parser.parse_args()
    frames = dict(zip(("train", "validation"), load_data(), strict=True))
    refs = references({name: len(frame) for name, frame in frames.items()})
    pools = {name: pool(frame, True) for name, frame in frames.items()}
    if not args.report_only:
        save_training(pools, refs[0])
    report = build_report(frames, pools, refs)
    write_json(MODELS / "catboost_metadata.json", report["contract"])
    write_json(DOCS / "catboost_report.json", report)
    print(report["examples_note"])
    for row in report["examples"]:
        print(row)
    print(report["catboost"])


if __name__ == "__main__":
    main()
