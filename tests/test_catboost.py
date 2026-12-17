import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor

from ml import train_catboost as cb
from ml.features import CATEGORICAL_FEATURES, FEATURES, SERVICE_COLUMNS, TARGET


class CatBoostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        index = np.arange(60)
        data = pd.DataFrame({name: index % 3 for name in CATEGORICAL_FEATURES})
        data["year"] = 2000 + index % 20
        data["odometer"] = index * 100 + 1
        data[TARGET] = 10000 + index % 20 * 700 - index * 50
        for name in SERVICE_COLUMNS:
            data[name] = index
        cls.train = data.iloc[:48]
        cls.validation = data.iloc[48:].assign(model="new")
        cls.a = cb.pool(cls.train, True)
        cls.b = cb.pool(cls.validation, True)
        cls.params = dict(cb.PARAMS, iterations=10, depth=3, thread_count=1, verbose=False)
        cls.model, cls.info = cb.fit(cls.a, cls.b, cls.params)

    def test_contract(self):
        self.assertEqual(self.a.get_feature_names(), FEATURES)
        self.assertEqual(self.a.shape, (48, 13))
        self.assertFalse(set(FEATURES).intersection([TARGET, *SERVICE_COLUMNS]))
        self.assertEqual(self.a.get_cat_feature_indices(), list(range(2, 13)))
        np.testing.assert_array_equal(self.a.get_label(), self.train[TARGET])

    def test_normalization(self):
        frame = self.train.iloc[:4].assign(model=[None, " ", " CaMry ", 42])
        result = cb.prepare(frame)
        self.assertEqual(result.model.tolist(), ["unknown", "unknown", "camry", "42"])
        for name in CATEGORICAL_FEATURES:
            self.assertTrue(all(isinstance(x, str) for x in result[name]))
        for name in cb.NUMERIC_FEATURES:
            self.assertTrue(pd.api.types.is_numeric_dtype(result[name]))

    def test_training_and_unknown(self):
        values = cb.predict(self.model, self.b)
        self.assertEqual(values.shape, (12,))
        self.assertTrue(np.isfinite(values).all())
        self.assertGreater(np.ptp(values), 0)
        self.assertGreater(self.model.tree_count_, 0)

    def test_seed(self):
        other, _ = cb.fit(self.a, self.b, self.params)
        np.testing.assert_allclose(cb.predict(other, self.b), cb.predict(self.model, self.b),
                                   rtol=1e-10)

    def test_history(self):
        info = self.info
        self.assertEqual(info["iterations_run"], 10)
        for group in ("learn", "validation"):
            for series in info["history"][group].values():
                self.assertEqual(len(series), 10)
        mae = info["history"]["validation"]["MAE"]
        self.assertEqual(info["best_iteration"], np.argmin(mae))
        self.assertEqual(info["tree_count"], info["best_iteration"] + 1)
        self.assertEqual(info["best_validation_mae"], min(mae))

    def test_cbm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "model.cbm")
            self.model.save_model(path)
            restored = CatBoostRegressor().load_model(path)
            cb.verify_contract(restored)
            expected = cb.predict(self.model, self.b)
            np.testing.assert_allclose(cb.predict(restored, self.b), expected)
            single = cb.pool(self.validation.iloc[[0]])
            np.testing.assert_allclose(cb.predict(restored, single), expected[:1])

    def test_early_stopping(self):
        # Обратная зависимость на контрольной выборке ухудшает ошибку с каждым шагом.
        train = self.train.assign(price=np.where(self.train.year < 2010, 1000, 20000))
        validation = train.assign(price=21000 - train.price)
        params = dict(self.params, depth=1, iterations=20, random_strength=0)
        with patch.dict(cb.FIT, early_stopping_rounds=3):
            model, info = cb.fit(cb.pool(train, True), cb.pool(validation, True), params)
        self.assertEqual(info["stop_reason"], "early_stopping")
        self.assertEqual(info["iterations_run"], info["best_iteration"] + 4)
        self.assertEqual(model.tree_count_, info["best_iteration"] + 1)

    def test_importance(self):
        ranking = cb.importance(self.model, dict.fromkeys(FEATURES, 1 / 13))
        self.assertEqual({row["feature"] for row in ranking}, set(FEATURES))
        self.assertAlmostEqual(sum(row["percent"] for row in ranking), 100)
        raw = self.model.get_feature_importance(thread_count=1)
        for i, row in enumerate(ranking, 1):
            self.assertEqual(row["rank"], i)
            self.assertAlmostEqual(row["raw"], raw[FEATURES.index(row["feature"])])

    def test_metadata(self):
        meta = cb.metadata()
        self.assertEqual(meta["features"], FEATURES)
        self.assertEqual(meta["categorical"], CATEGORICAL_FEATURES)
        self.assertEqual(meta["types"]["year"], "integer")
        self.assertEqual(meta["inclusive_bounds"], {"year": (1990, 2027), "odometer": (1, 500000)})
        self.assertEqual(meta["units"], {"price": "USD", "odometer": "miles"})
        self.assertEqual(meta["missing_category"], "unknown")

    def test_strict_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "values.json"
            cb.write_json(path, [np.int64(4), np.float32(0.5), np.float64(3)])
            self.assertEqual(json.loads(path.read_text()), [4, 0.5, 3])
            for value in (np.nan, np.inf, -np.inf):
                with self.assertRaises(ValueError):
                    cb.write_json(path, [value])

    def test_report_recovery(self):
        demo = self.validation[FEATURES].iloc[:2].astype({k: str for k in CATEGORICAL_FEATURES})
        forest = {
            "examples": [{"features": row, "unknown_model": True}
                         for row in demo.to_dict("records")],
            "examples_note": "Пример",
            "feature_importance": {"original": dict.fromkeys(FEATURES, 1 / 13)},
        }
        refs = demo, {}, {"dummy_regressor": {"mae_usd": 5000}}, forest
        split = {"splits": {"test": {"rows": 3}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.multiple(cb, MODELS=root, DOCS=root, MODEL=root / "model.cbm",
                               CHECKPOINT=root / "history.joblib"),
                patch.object(cb, "load_data", return_value=[self.train, self.validation]),
                patch.object(cb, "references", return_value=refs),
                patch.object(cb, "read_report", return_value=split),
                patch.object(cb, "fit", return_value=(self.model, self.info.copy())) as fit,
                patch("sys.argv", ["train_catboost", "--report-only"]),
                patch("builtins.print"),
            ):
                cb.save_training({"train": self.a, "validation": self.b}, demo)
                cb.main()
                fit.assert_called_once()
            report = json.loads((root / "catboost_report.json").read_text("utf-8"))
            self.assertEqual(report["training"]["history"], self.info["history"])
            self.assertEqual(report["serialization"]["validation_max_abs_diff"], 0)
            self.assertEqual(report["rows"]["validation"], 12)
            self.assertEqual(report["contract"]["features"], FEATURES)
            self.assertAlmostEqual(report["mae_improvement_percent"]["dummy_regressor"],
                                   100 * (1 - report["catboost"]["validation"]["mae_usd"] / 5000))
