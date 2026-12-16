import json
import platform
import shutil
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
import scipy
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from ml.features import CATEGORICAL_FEATURES, FEATURES, NUMERIC_FEATURES, TARGET
from ml.split_data import RANDOM_STATE, write_json
from ml.train_linear_regression import DOCS, ROOT, describe_matrix, load_data, metrics

MODELS = ROOT / "models"
COMPRESSION = ("zlib", 3)


def build_pipeline(n_estimators=50, max_depth=20):
    transform = ColumnTransformer([
        ("numeric", "passthrough", NUMERIC_FEATURES),
        ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=True,
                                      min_frequency=10), CATEGORICAL_FEATURES),
    ], sparse_threshold=1.0)
    forest = RandomForestRegressor(
        n_estimators=n_estimators, max_depth=max_depth, min_samples_split=10,
        min_samples_leaf=5, max_features=0.5, bootstrap=True, random_state=RANDOM_STATE,
        n_jobs=2,
    )
    return Pipeline([("preprocessing", transform), ("forest", forest)])


def importance(model):
    transform = model.named_steps["preprocessing"]
    encoder = transform.named_transformers_["categorical"]
    weights = model.named_steps["forest"].feature_importances_
    names = transform.get_feature_names_out()
    blocks = transform.output_indices_
    totals = dict(zip(NUMERIC_FEATURES, weights[blocks["numeric"]], strict=True))
    # При drop=None каждая группа редких категорий занимает один столбец.
    pos = blocks["categorical"].start
    for name, categories, rare in zip(encoder.feature_names_in_, encoder.categories_,
                                      encoder.infrequent_categories_, strict=True):
        width = len(categories) if rare is None else len(categories) - len(rare) + 1
        totals[name] = float(weights[pos:pos + width].sum())
        pos += width
    if pos != blocks["categorical"].stop or set(totals) != set(FEATURES):
        raise ValueError("Нарушена структура блоков признаков")
    np.testing.assert_allclose([sum(totals.values()), weights.sum()], 1.0, atol=1e-10)
    return {
        "original": dict(sorted(totals.items(), key=lambda item: -item[1])),
        "sum": float(sum(totals.values())),
        "top_20_encoded": [{"feature": names[i], "importance": float(weights[i])}
                           for i in np.argsort(-weights)[:20]],
    }


def tree_stats(forest):
    depths = [tree.get_depth() for tree in forest.estimators_]
    nodes = [tree.tree_.node_count for tree in forest.estimators_]
    return {
        "count": len(depths), "min_depth": min(depths), "mean_depth": float(np.mean(depths)),
        "max_depth": max(depths), "nodes": sum(nodes), "mean_nodes": float(np.mean(nodes)),
        "leaves": int(sum(tree.get_n_leaves() for tree in forest.estimators_)),
        "features": forest.n_features_in_,
    }


def save_checked(model, path, x, expected):
    start = perf_counter()
    joblib.dump(model, path, compress=COMPRESSION)
    saved = perf_counter()
    restored = joblib.load(path)
    loaded = perf_counter()
    for count in (1, len(x)):
        np.testing.assert_allclose(restored.predict(x.iloc[:count]), expected[:count],
                                   rtol=1e-10, atol=1e-8, equal_nan=False)
    return restored, {
        "file": path.name, "bytes": path.stat().st_size, "compression": list(COMPRESSION),
        "save_seconds": saved - start, "load_seconds": loaded - saved,
        "reload_verified": True, "single_verified": True, "batch_rows_verified": len(x),
        "rtol": 1e-10, "atol": 1e-8,
    }


def train_forest(train, validation, path, model):
    forest = model.named_steps["forest"]
    print(f"Обучение на {len(train)} строках, деревьев: {forest.n_estimators}", flush=True)
    start = perf_counter()
    model.fit(train[FEATURES], train[TARGET])
    elapsed = perf_counter() - start
    print("Обучение завершено за", elapsed, "с", flush=True)
    forest.set_params(verbose=0)
    return evaluate(train, validation, path, model, elapsed)


def evaluate(train, validation, path, model, fit_seconds):
    x, valid = train[FEATURES], validation[FEATURES]
    forest = model.named_steps["forest"]
    result = {"fit_seconds": fit_seconds, "predict_seconds": {}}
    transform = model.named_steps["preprocessing"]
    encoder = transform.named_transformers_["categorical"]
    prep = {
        "numeric": "passthrough", "sparse_threshold": transform.sparse_threshold,
        "one_hot_encoder": {**encoder.get_params(), "dtype": np.dtype(encoder.dtype).name},
        "encoded_categorical_features": len(encoder.get_feature_names_out()),
        "total_features": forest.n_features_in_,
    }
    for name, inputs, frame in [("train", x, train), ("validation", valid, validation)]:
        prep[name] = describe_matrix(transform, inputs)
        start = perf_counter()
        predictions = model.predict(inputs)
        result["predict_seconds"][name] = perf_counter() - start
        result[name] = metrics(frame[TARGET], predictions)
    restored, result["artifact"] = save_checked(model, path, valid, predictions)
    result["parameters"] = forest.get_params()
    return restored, {
        "target": TARGET, "features": FEATURES, "rows": {"train": len(x), "validation": len(valid)},
        "random_forest": result, "preprocessing": prep, "trees": tree_stats(forest),
        "feature_importance": importance(model),
        "validation_minus_train": {
            key: result["validation"][key] - result["train"][key]
            for key in ("mae_usd", "rmse_usd", "r2", "mape_percent", "median_absolute_error_usd")
        },
        "versions": {"python": platform.python_version(), "numpy": np.__version__,
                     "pandas": pd.__version__, "sklearn": sklearn.__version__,
                     "scipy": scipy.__version__, "joblib": joblib.__version__},
        "limitations": [
            "Стартовые параметры без подбора. Test не оценивался.",
            "Лес усредняет обучающие цены и не экстраполирует за их диапазон.",
            "Новая категория даёт нули в своём блоке. Редкие категории объединены.",
            "Важность по снижению неоднородности может завышать вклад признаков с большим числом значений и не доказывает причинность.",
        ],
    }


def compare(report, previous, model, demo, references):
    current = report["random_forest"]["validation"]
    report["validation_comparison"] = {
        **{key: previous[key]["validation"] for key in references}, "random_forest": current,
    }
    report["mae_improvement_percent"] = {
        key: 100 * (1 - current["mae_usd"] / previous[key]["validation"]["mae_usd"])
        for key in references
    }
    note = "Прогнозы моделей. Рыночные цены не подтверждены."
    print(note)
    report["examples_note"] = note
    report["examples"] = []
    for i, prediction in enumerate(model.predict(demo)):
        row = {
            "features": previous["examples"][i]["features"],
            "unknown_model": previous["examples"][i]["unknown_model"],
            **{key: float(values[i]) for key, values in references.items()},
            "random_forest": float(prediction),
            "forest_minus_linear_usd": float(prediction - references["linear_regression"][i]),
        }
        print(row)
        report["examples"].append(row)


def main():
    free = shutil.disk_usage(ROOT).free
    print("Свободно байт:", free, flush=True)
    train, validation = load_data()
    previous = json.loads((DOCS / "linear_regression_report.json").read_text(encoding="utf-8"))
    if previous["features"] != FEATURES or previous["rows"] != {
        "train": len(train), "validation": len(validation)
    }:
        raise ValueError("Контракт или размеры выборок не совпадают с отчётом")
    examples = previous["examples"]
    demo = pd.DataFrame([row["features"] for row in examples])[FEATURES]
    references = {
        name: joblib.load(MODELS / f"{name}.joblib").predict(demo)
        for name in ("dummy_regressor", "linear_regression")
    }
    np.testing.assert_allclose(references["linear_regression"], [e["prediction_usd"] for e in examples])
    np.testing.assert_allclose(references["dummy_regressor"], train[TARGET].median())
    model = build_pipeline().set_params(forest__verbose=2)
    restored, report = train_forest(train, validation, MODELS / "random_forest.joblib", model)
    compare(report, previous, restored, demo, references)
    write_json(DOCS / "random_forest_report.json", report)
    print(report["random_forest"], report["mae_improvement_percent"])


if __name__ == "__main__":
    main()
