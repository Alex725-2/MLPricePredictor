import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from ml import evaluate_models as ev
from ml.features import SERVICE_COLUMNS


class EvaluationTests(unittest.TestCase):
    def test_metrics_and_negative(self):
        actual = np.array([1000., 2000.])
        predicted = np.array([-100., 2100.])
        scores = ev.test_metrics(actual, predicted)
        self.assertEqual(scores["mae_usd"], 600)
        self.assertAlmostEqual(scores["rmse_usd"], np.sqrt(610000))
        self.assertAlmostEqual(scores["r2"], -1.44)
        self.assertAlmostEqual(scores["mape_percent"], 57.5)
        self.assertEqual(scores["negative_count"], 1)
        self.assertEqual(scores["negative_percent"], 50)
        self.assertEqual(scores["min_usd"], -100)
        self.assertEqual(scores["mean_signed_error_usd"], -500)
        group = ev.summary(actual, predicted)
        for key in ("mae_usd", "rmse_usd", "mape_percent", "mean_signed_error_usd"):
            self.assertAlmostEqual(scores[key], group["metrics"][key])
        self.assertIsNone(ev.summary(actual[:0], predicted[:0])["metrics"])

    def test_invalid_predictions(self):
        for values in ([1], [1, np.inf], [1, -np.inf], [np.nan, 2]):
            with self.assertRaises(ValueError):
                ev.test_metrics(np.ones(2), np.array(values))

    def test_comparison(self):
        scores = {
            name: {"validation": dict.fromkeys(ev.DELTA_KEYS, 7),
                   "test": dict.fromkeys(ev.DELTA_KEYS, value)}
            for name, value in zip(ev.FILES, [10, 8, 3, 4], strict=True)
        }
        result = ev.compare(scores)
        self.assertEqual(result["test_mae_ranking"][0], "random_forest")
        self.assertFalse(result["test_leader_matches_primary"])
        self.assertEqual(result["test_minus_validation"]["catboost"]["mae_usd"], -3)
        self.assertEqual(result["mae_reduction_vs_dummy_percent"]["catboost"], 60)
        self.assertEqual(result["catboost_mae_reduction_percent"]["linear_regression"], 50)
        self.assertLess(result["catboost_mae_reduction_percent"]["random_forest"], 0)
        self.assertIsNone(ev.improvement(0, 3))

    def test_distribution(self):
        actual = np.full(5, 10000.)
        data = ev.distribution(actual, actual + [0, -1000, 2000, 5000, 11000])
        self.assertEqual(data["absolute_usd"]["cumulative_percent"], [40, 60, 80, 80])
        self.assertEqual(data["relative_percent"]["cumulative_percent"], [40, 60, 60, 80])
        self.assertEqual(data["absolute_usd"]["histogram_counts"], [2, 1, 1, 0, 1])
        self.assertEqual(data["relative_percent"]["histogram_counts"], [2, 1, 0, 1, 1])
        percentiles = data["absolute_percentiles_usd"]
        for key, value in zip(("p50", "p75", "p90", "p95", "p99"), (2000, 5000, 8600, 9800, 10760)):
            self.assertAlmostEqual(percentiles[key], value)

    def test_boundaries(self):
        frame = pd.DataFrame({"price": ev.BINS["price"] * 2, "year": ev.BINS["year"] * 2,
                              "odometer": [1, 500000] * 7, "manufacturer": list("abcdefghijklmn")})
        groups = ev.groups(frame)
        self.assertEqual([int(mask.sum()) for mask in groups["price"].values()], [2]*5 + [4])
        self.assertEqual(groups["manufacturer"]["Прочие"].sum(), 4)
        for masks in groups.values():
            np.testing.assert_array_equal(np.sum(list(masks.values()), axis=0), np.ones(len(frame)))
        frame.loc[0, "price"] = 100001
        with self.assertRaises(ValueError):
            ev.groups(frame)

    def test_sample(self):
        actual = np.arange(500.)
        data = {name: actual + 1 for name in ev.FILES}
        rows = ev.sample(actual, data)
        self.assertEqual(rows, ev.sample(actual, data))
        self.assertEqual(len({row["actual_usd"] for row in rows}), 300)
        for row in rows:
            self.assertEqual(set(row), {"actual_usd", *ev.FILES})
            self.assertEqual(row["catboost"], row["actual_usd"] + 1)
        self.assertEqual(len(ev.sample(actual[:3], data)), 3)

    def test_contract(self):
        self.assertEqual(ev.FEATURES, ev.NUMERIC_FEATURES + ev.CATEGORICAL_FEATURES)
        self.assertEqual(len(set(ev.FEATURES)), 13)
        self.assertFalse(set(ev.FEATURES).intersection([ev.TARGET, *SERVICE_COLUMNS]))

    def test_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            values = np.array([1000., 3000.])
            data = {"test": ev.test_metrics(values, values), "train": None,
                    "distribution": ev.distribution(values, values)}
            ev.write_json(path, data)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)
            with self.assertRaises(ValueError):
                ev.write_json(path, {"value": np.inf})

    def test_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example.cbm"
            path.write_bytes(b"abc")
            files = {"example": path}
            before = ev.hashes(files)
            self.assertEqual(before["example"],
                             "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
            self.assertEqual(ev.verify_hashes(before, files), before)
            path.write_bytes(b"abd")
            with self.assertRaises(ValueError):
                ev.verify_hashes(before, files)
