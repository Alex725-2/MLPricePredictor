import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import issparse

from ml.features import CATEGORICAL_FEATURES, FEATURES, SERVICE_COLUMNS, TARGET
from ml.train_random_forest import ROOT, build_pipeline, train_forest


class ForestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = ROOT / ".tmp"
        temp.mkdir(exist_ok=True)
        directory = TemporaryDirectory(dir=temp)
        cls.addClassCleanup(directory.cleanup)
        cls.path = Path(directory.name) / "forest.joblib"
        cls.train = pd.DataFrame({
            **{name: "common" for name in CATEGORICAL_FEATURES},
            "year": 2015, "odometer": 50000,
            "model": ["a_b"] * 20 + ["c"] * 16 + ["d", "e"] * 2,
            "paint_color": ["dark_blue", "light_green"] * 20,
            TARGET: [1000] * 20 + [5000] * 20,
            **{name: "private" for name in SERVICE_COLUMNS},
        })
        valid = cls.train.iloc[:5].assign(model="unseen")
        cls.model, cls.report = train_forest(cls.train, valid, cls.path, build_pipeline(5, 4))
        cls.x = cls.train[FEATURES]
        cls.valid = valid[FEATURES]

    def test_predictions(self):
        values = self.model.predict(self.x)
        self.assertEqual(values.shape, (40,))
        self.assertTrue(np.all((values >= 1000) & (values <= 5000)))
        self.assertLess(values[:20].mean(), values[20:].mean())

    def test_unknown(self):
        self.assertTrue(np.isfinite(self.model.predict(self.valid)).all())
        encoder = self.model.named_steps["preprocessing"].named_transformers_["categorical"]
        self.assertNotIn("unseen", encoder.categories_[CATEGORICAL_FEATURES.index("model")])

    def test_sparse_passthrough(self):
        matrix = self.model.named_steps["preprocessing"].transform(self.x)
        self.assertTrue(issparse(matrix))
        self.assertEqual(matrix[0, 0], 2015)
        self.assertEqual(matrix[0, 1], 50000)

    def test_contract(self):
        self.assertEqual(list(self.model.feature_names_in_), FEATURES)
        self.assertTrue(set(FEATURES).isdisjoint([TARGET, *SERVICE_COLUMNS]))

    def test_reload(self):
        loaded = joblib.load(self.path)
        batch = loaded.predict(self.valid)
        np.testing.assert_allclose(loaded.predict(self.valid.iloc[:1]), batch[:1])
        self.assertEqual(batch.shape, (5,))
        self.assertTrue(self.report["random_forest"]["artifact"]["reload_verified"])

    def test_repeatable(self):
        second = build_pipeline(5, 4).fit(self.x, self.train[TARGET])
        np.testing.assert_allclose(self.model.predict(self.x), second.predict(self.x))

    def test_importance(self):
        weights = self.report["feature_importance"]["original"]
        self.assertEqual(set(weights), set(FEATURES))
        self.assertAlmostEqual(sum(weights.values()), 1)
        self.assertGreater(weights["model"], 0)
        transform = self.model.named_steps["preprocessing"]
        names = transform.get_feature_names_out()
        raw = self.model.named_steps["forest"].feature_importances_
        for name in ("model", "paint_color"):
            mask = np.char.startswith(names.astype(str), "categorical__" + name + "_")
            self.assertAlmostEqual(weights[name], raw[mask].sum())
        self.assertEqual(np.char.startswith(names.astype(str), "categorical__model_").sum(), 3)

    def test_json(self):
        data = json.dumps(self.report, allow_nan=False)
        self.assertNotIn("private", data)
        self.assertEqual(json.loads(data)["trees"]["count"], 5)
