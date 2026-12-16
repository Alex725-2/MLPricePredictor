import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import issparse

from ml.features import CATEGORICAL_FEATURES, FEATURES, SERVICE_COLUMNS, TARGET
from ml.train_linear_regression import ROOT, metrics, train_models


class LinearRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = ROOT / ".tmp"
        temp.mkdir(exist_ok=True)
        directory = TemporaryDirectory(dir=temp)
        cls.addClassCleanup(directory.cleanup)
        cls.path = Path(directory.name)
        cls.train = pd.DataFrame({
            **{col: "common" for col in CATEGORICAL_FEATURES},
            "year": 2000 + np.arange(30), "odometer": 50000,
            "model": ["a"] * 10 + ["b"] * 11 + ["c"] * 8 + ["d"],
            TARGET: 1000 + 100 * np.arange(30),
            **{col: "private" for col in SERVICE_COLUMNS},
        })
        cls.valid = cls.train.iloc[:4].copy()
        cls.valid["model"] = "new"
        with redirect_stdout(StringIO()):
            cls.model, cls.report = train_models(cls.train, cls.valid, cls.path)
        cls.x = cls.valid[FEATURES]
        cls.transform = cls.model.named_steps["preprocessing"]

    def test_pipeline(self):
        self.assertEqual(list(self.model.feature_names_in_), FEATURES)
        self.assertEqual(self.transform.named_transformers_["numeric"].mean_[0], 2014.5)
        np.testing.assert_allclose(self.model.predict(self.train[FEATURES]), self.train.price,
                                   atol=0.01)

    def test_dummy(self):
        dummy = joblib.load(self.path / "dummy_regressor.joblib")
        np.testing.assert_array_equal(dummy.predict(self.x), [2450] * 4)

    def test_unknown(self):
        encoder = self.transform.named_transformers_["categorical"]
        self.assertNotIn("new", encoder.categories_[CATEGORICAL_FEATURES.index("model")])
        self.assertTrue(np.isfinite(self.model.predict(self.x)).all())

    def test_rare(self):
        self.assertEqual(self.report["preprocessing"]["rare_categories"], 2)
        a, b = [self.transform.transform(self.x.assign(model=name)) for name in ("c", "d")]
        self.assertEqual((a != b).nnz, 0)
        self.assertGreater((a != self.transform.transform(self.x.assign(model="a"))).nnz, 0)

    def test_sparse(self):
        self.assertTrue(issparse(self.transform.transform(self.x)))

    def test_reload_single_batch(self):
        loaded = joblib.load(self.path / "linear_regression.joblib")
        batch = loaded.predict(self.x)
        self.assertEqual(batch.shape, (4,))
        np.testing.assert_allclose(loaded.predict(self.x.iloc[:1]), batch[:1])
        self.assertTrue(self.report["linear_regression"]["artifact"]["reload_verified"])

    def test_features(self):
        self.assertTrue(set(self.model.feature_names_in_).isdisjoint([TARGET, *SERVICE_COLUMNS]))

    def test_metrics(self):
        values = metrics([2, 4], [-1, 5])
        self.assertEqual(values["mae_usd"], 2)
        self.assertAlmostEqual(values["rmse_usd"], np.sqrt(5))
        self.assertEqual(values["r2"], -4)
        self.assertEqual(values["mape_percent"], 87.5)
        self.assertEqual(values["median_absolute_error_usd"], 2)
        self.assertEqual(values["negative_count"], 1)
        self.assertEqual(values["negative_percent"], 50)

    def test_json(self):
        data = json.dumps(self.report, allow_nan=False)
        self.assertNotIn("private", data)
        self.assertEqual(json.loads(data)["rows"], {"train": 30, "validation": 4})
