import json
import unittest

import numpy as np
import pandas as pd

from ml.features import CATEGORICAL_FEATURES, FEATURES, SERVICE_COLUMNS, TARGET
from ml.split_data import analytics, classify_vin, connected_groups, split_data


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.frame = pd.DataFrame({
            **{col: "unknown" for col in CATEGORICAL_FEATURES},
            "id": range(40), "year": 2015, "odometer": range(1, 41),
            "price": range(5000, 5040), "VIN": "", "posting_date": "",
        })
        self.frame.loc[:4, "VIN"] = [
            " abcd1234567890123 ", "ABCD1234567890123", None,
            "EFGH1234567890123", "EFGH1234567890123",
        ]
        self.frame.loc[1:3, "odometer"] = 2

    def test_vin(self):
        values = pd.Series([None, " ", "bad", "0" * 17, "I" * 17, "X" * 17])
        vins, stats = classify_vin(values)
        self.assertEqual((stats["missing"], stats["invalid"]), (2, 4))
        self.assertEqual(len(set(connected_groups(range(6), vins))), 6)

    def test_transitive_vin_and_key(self):
        vins, _ = classify_vin(self.frame.VIN)
        self.assertEqual(vins[0], vins[1])
        groups = connected_groups([0, 1, 1, 1, 2], vins[:5])
        self.assertEqual(len(set(groups)), 1)
        parts, _ = split_data(self.frame)
        self.assertTrue(any(set(range(5)) <= set(idx) for idx in parts.values()))

    def test_reproducibility(self):
        first, _ = split_data(self.frame)
        second, _ = split_data(self.frame.assign(price=42))
        for name in first:
            np.testing.assert_array_equal(first[name], second[name])

    def test_partition(self):
        parts, report = split_data(self.frame)
        self.assertEqual(set(parts), {"train", "validation", "test"})
        self.assertCountEqual(np.concatenate(list(parts.values())), range(len(self.frame)))
        for counts in report["intersections"].values():
            self.assertEqual(sum(counts.values()), 0)

    def test_contract(self):
        self.assertEqual(len(set(FEATURES)), 13)
        self.assertTrue(set(FEATURES).isdisjoint([TARGET] + SERVICE_COLUMNS))

    def test_reports(self):
        _, report = split_data(self.frame)
        summary = analytics(self.frame)
        for data in (report, summary):
            encoded = json.dumps(data, allow_nan=False)
            self.assertEqual(json.loads(encoded), data)
            self.assertNotIn("ABCD1234567890123", encoded)
        for key in ("year", "price_usd", "odometer_miles", "manufacturers"):
            self.assertEqual(sum(row["count"] for row in summary[key]), len(self.frame))
        self.assertEqual(summary["year"][0]["median_price"], 5019.5)
