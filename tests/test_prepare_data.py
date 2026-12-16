import json
import unittest
from io import StringIO

import pandas as pd

from ml.prepare_data import COLUMNS, prepare_data, read_data


def run_rows(*rows):
    base = dict(price="15000", year=2015, odometer=80000,
                manufacturer=" Ford ", model=" FOCUS ")
    raw = pd.DataFrame([dict(base, id=str(i)) | row for i, row in enumerate(rows)],
                       columns=COLUMNS)
    clean, report = prepare_data(raw)
    json.dumps(report, allow_nan=False)
    assert len(rows) == len(clean) + sum(report["removed"].values())
    return clean, report


class PreparationTests(unittest.TestCase):
    def test_bounds(self):
        clean, _ = run_rows(
            dict(price=1000, year=1990, odometer=1),
            dict(price=100000, year=2027, odometer=500000),
            dict(price=999), dict(price=100001), dict(year=1989), dict(year=2028),
            dict(odometer=0), dict(odometer=500001), dict(year=2010.5),
        )
        self.assertEqual(clean.id.tolist(), ["0", "1"])

    def test_invalid_numbers(self):
        clean, report = run_rows(
            *[{col: val} for col in ("price", "year", "odometer")
              for val in (None, "bad", "inf", "-inf", "NaN")],
            dict(price="1000000000000000000000000"),
        )
        self.assertTrue(clean.empty)
        self.assertIsNone(report["after"]["numeric"]["price"]["mean"])

    def test_categories(self):
        clean, _ = run_rows(dict(manufacturer=None), dict(model="  "),
                            dict(manufacturer=" "), dict(model=None),
                            dict(fuel=" GAS ", drive="  "))
        self.assertEqual(len(clean), 1)
        row = clean.iloc[0]
        self.assertEqual((row.manufacturer, row.model, row.fuel), ("ford", "focus", "gas"))
        self.assertEqual((row.drive, row.condition), ("unknown", "unknown"))

    def test_duplicates(self):
        old = dict(id="1", VIN="ABC", posting_date="2026-10-01T11:00:00+03:00")
        clean, report = run_rows(old, old, old | dict(posting_date="2026-10-01T09:00:00Z"),
                                 old | dict(id="2"), old | dict(posting_date="bad"),
                                 old | dict(price=0, posting_date="2026-11-01"))
        self.assertEqual(clean.id.tolist(), ["1", "2"])
        self.assertEqual(clean.posting_date.iloc[0], pd.Timestamp("2026-10-01T09:00Z"))
        self.assertEqual(report["removed"]["exact_duplicates"], 1)
        self.assertEqual(report["removed"]["repeated_id"], 2)
        for key in ("VIN", "vehicle"):
            self.assertEqual(report["after"]["duplicates"][key]["extra_rows"], 1)

    def test_missing_ids_and_ties(self):
        clean, report = run_rows(dict(id=None), dict(id=" ", VIN="  "),
                                 dict(id="3"), dict(id="3", price=20000))
        self.assertEqual(clean.price.tolist(), [15000, 15000, 15000])
        self.assertEqual(report["before"]["duplicates"]["VIN"]["groups"], 0)
        self.assertTrue(clean.posting_date.isna().all())

    def test_csv_types(self):
        csv = pd.DataFrame([dict(id="001", price="1234")], columns=COLUMNS).to_csv(index=False)
        row = read_data(StringIO(csv)).iloc[0]
        self.assertEqual((row.id, row.price), ("001", "1234"))


if __name__ == "__main__":
    unittest.main()
