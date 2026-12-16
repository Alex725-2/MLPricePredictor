import json
import platform
import warnings
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
import scipy
import sklearn
from scipy.sparse import issparse
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import (
    mean_absolute_error, mean_absolute_percentage_error, median_absolute_error,
    r2_score, root_mean_squared_error,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from ml.features import (
    CATEGORICAL_FEATURES, FEATURES, NUMERIC_FEATURES, SERVICE_COLUMNS, TARGET,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed"
DOCS = ROOT / "docs"


def load_data():
    report = json.loads((DOCS / "dataset_split_report.json").read_text(encoding="utf-8"))
    zeros = dict.fromkeys(["id", "usable_vin", "vehicle_key", "group"], 0)
    pairs = ["train_validation", "train_test", "validation_test"]
    if report["intersections"] != dict.fromkeys(pairs, zeros) or not report["csv_roundtrip_verified"]:
        raise ValueError("Разделение не прошло проверку пересечений или сохранения")
    if len(set(FEATURES)) != 13 or set(FEATURES) & {TARGET, *SERVICE_COLUMNS}:
        raise ValueError("Нарушен контракт признаков")
    frames = []
    for name in ("train", "validation", "test"):
        # Для Test проверяем только число строк.
        cols = ["id"] if name == "test" else FEATURES + [TARGET]
        frame = pd.read_csv(DATA / f"{name}.csv", usecols=cols, keep_default_na=False)
        if len(frame) != report["splits"][name]["rows"]:
            raise ValueError(f"Размер {name} не совпадает с отчётом")
        if name != "test":
            frames.append(frame)
    return frames


def build_pipeline():
    encoder = OneHotEncoder(handle_unknown="ignore", sparse_output=True, min_frequency=10)
    transform = ColumnTransformer([
        ("numeric", StandardScaler(), NUMERIC_FEATURES),
        ("categorical", encoder, CATEGORICAL_FEATURES),
    ], sparse_threshold=1.0)
    return Pipeline([("preprocessing", transform), ("regression", LinearRegression())])


def metrics(actual, predicted):
    return {
        "mae_usd": float(mean_absolute_error(actual, predicted)),
        "rmse_usd": float(root_mean_squared_error(actual, predicted)),
        "r2": float(r2_score(actual, predicted)),
        "mape_percent": float(mean_absolute_percentage_error(actual, predicted) * 100),
        "median_absolute_error_usd": float(median_absolute_error(actual, predicted)),
        "negative_count": int(np.count_nonzero(np.asarray(predicted) < 0)),
        "negative_percent": float(np.mean(np.asarray(predicted) < 0) * 100),
        "min_usd": float(np.min(predicted)), "max_usd": float(np.max(predicted)),
    }


def describe_matrix(transform, x):
    matrix = transform.transform(x)
    if not issparse(matrix):
        raise ValueError("Ожидалась разреженная матрица")
    density = matrix.nnz / (matrix.shape[0] * matrix.shape[1])
    return {
        "type": type(matrix).__name__, "shape": list(matrix.shape),
        "nnz": int(matrix.nnz), "density": density, "sparsity": 1 - density,
    }


def describe_preprocessing(model, train, validation):
    transform = model.named_steps["preprocessing"]
    encoder = transform.named_transformers_["categorical"]
    rare = {name: 0 if values is None else len(values)
            for name, values in zip(CATEGORICAL_FEATURES, encoder.infrequent_categories_)}
    return {
        "sparse_threshold": transform.sparse_threshold,
        "standard_scaler": transform.named_transformers_["numeric"].get_params(),
        "one_hot_encoder": {**encoder.get_params(), "dtype": np.dtype(encoder.dtype).name},
        "rare_by_feature": rare, "rare_categories": sum(rare.values()),
        "encoded_categorical_features": len(encoder.get_feature_names_out()),
        "total_features": model.named_steps["regression"].n_features_in_,
        "train": describe_matrix(transform, train),
        "validation": describe_matrix(transform, validation),
    }


def save_and_verify(model, path, x, expected):
    joblib.dump(model, path)
    restored = joblib.load(path)
    for count in (1, len(x)):
        np.testing.assert_allclose(restored.predict(x.iloc[:count]), expected[:count],
                                   rtol=1e-10, atol=1e-8, equal_nan=False)
    return restored, {
        "file": path.name, "bytes": path.stat().st_size, "reload_verified": True,
        "single_verified": True, "batch_rows_verified": len(x), "rtol": 1e-10, "atol": 1e-8,
    }


def examples(model, train):
    cars = [("toyota", "camry"), ("bmw", "x5"), ("ford", "focus"),
            ("mercedes-benz", "e-class"), ("chevrolet", "silverado 1500")]
    rows = []
    for maker, name in cars:
        matches = train.loc[(train.manufacturer == maker) & (train.model == name), FEATURES]
        rows.append(matches.loc[matches.eq("unknown").sum(axis=1).idxmin()])
    demo = pd.DataFrame(rows).reset_index(drop=True)
    unknown = "__unseen_vehicle_model__"
    if unknown in set(train.model):
        raise ValueError("Контрольная категория уже встречалась")
    demo = pd.concat([demo, demo.iloc[:1].assign(model=unknown)], ignore_index=True)
    predictions = model.predict(demo)
    return [{"features": row, "prediction_usd": float(value), "unknown_model": row["model"] == unknown}
            for row, value in zip(demo.to_dict("records"), predictions)]


def train_models(train, validation, directory):
    directory.mkdir(exist_ok=True, parents=True)
    x, valid = train[FEATURES], validation[FEATURES]
    report = {
        "rows": {"train": len(x), "validation": len(valid)}, "features": FEATURES,
        "target": TARGET, "numeric": NUMERIC_FEATURES, "categorical": CATEGORICAL_FEATURES,
        "versions": {"python": platform.python_version(), "numpy": np.__version__,
                     "pandas": pd.__version__, "sklearn": sklearn.__version__,
                     "scipy": scipy.__version__, "joblib": joblib.__version__},
        "limitations": [
            "Линейная модель не учитывает взаимодействия и нелинейности без дополнительных признаков.",
            "Цена не ограничена снизу. Отрицательные прогнозы включены в метрики.",
            "Редкие категории объединены. Неизвестная категория даёт нули в своём блоке.",
            "MAPE чувствительна к низким ценам. Качество на Test пока не измерялось.",
        ],
    }
    for name, model in [("dummy_regressor", DummyRegressor(strategy="median")),
                        ("linear_regression", build_pipeline())]:
        start = perf_counter()
        model.fit(x, train[TARGET])
        result = report[name] = {"fit_seconds": perf_counter() - start, "predict_seconds": {}}
        if isinstance(model, Pipeline):
            result["parameters"] = model.named_steps["regression"].get_params()
            report["preprocessing"] = describe_preprocessing(model, x, valid)
            datasets = [("train", x, train), ("validation", valid, validation)]
        else:
            result["parameters"] = model.get_params()
            datasets = [("validation", valid, validation)]
        for split, inputs, frame in datasets:
            start = perf_counter()
            predictions = model.predict(inputs)
            result["predict_seconds"][split] = perf_counter() - start
            result[split] = metrics(frame[TARGET], predictions)
        restored, result["artifact"] = save_and_verify(
            model, directory / f"{name}.joblib", valid, predictions
        )
        print(name, result, flush=True)
    baseline = report["dummy_regressor"]["validation"]["mae_usd"]
    linear = report["linear_regression"]
    report["validation_mae_improvement_percent"] = (
        100 * (1 - linear["validation"]["mae_usd"] / baseline) if baseline else None
    )
    report["validation_minus_train"] = {
        key: linear["validation"][key] - linear["train"][key]
        for key in ("mae_usd", "rmse_usd", "r2", "mape_percent", "median_absolute_error_usd")
    }
    return restored, report


def main():
    train, validation = load_data()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model, report = train_models(train, validation, ROOT / "models")
        report["examples"] = examples(model, train)
    report["warnings"] = [f"{w.category.__name__}: {w.message}" for w in caught]
    for message in report["warnings"]:
        print(message)
    report["examples_note"] = "Прогнозы модели на примерах из Train и с новой категорией. Рыночные цены не подтверждены."
    print(report["examples_note"])
    for row in report["examples"]:
        print(row)
    path = DOCS / "linear_regression_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


if __name__ == "__main__":
    main()
