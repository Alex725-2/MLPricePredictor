import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/raw/vehicles.csv"
OUTPUT = ROOT / "data/processed/vehicles_clean.csv"
REPORT = ROOT / "docs/data_quality_report.json"

PRICE_RANGE = (1000, 100000)
YEAR_RANGE = (1990, 2027)
ODOMETER_RANGE = (1, 500000)
COLUMNS = (
    "id VIN price year manufacturer model condition cylinders fuel odometer "
    "transmission drive type paint_color title_status state posting_date"
).split()
NUMERIC = ["price", "year", "odometer"]
METADATA = ["id", "VIN", "posting_date"]
CATEGORIES = [c for c in COLUMNS if c not in NUMERIC + METADATA]
REQUIRED = ["manufacturer", "model"]
VEHICLE_KEY = ["manufacturer", "model", "year", "odometer"]


def read_data(path):
    # Строковый тип сохраняет ведущие нули ID и исключает смешанные типы цены.
    return pd.read_csv(path, usecols=COLUMNS, dtype="string")[COLUMNS]


def normalize(raw):
    frame = raw.copy()
    for col in CATEGORIES + ["id", "VIN"]:
        values = frame[col].astype("string").str.strip()
        frame[col] = values.replace("", pd.NA)
    for col in CATEGORIES:
        frame[col] = frame[col].str.lower()
    for col in NUMERIC:
        frame[col] = pd.to_numeric(frame[col], errors="coerce").astype("float64")
    frame["posting_date"] = pd.to_datetime(
        frame["posting_date"], format="mixed", utc=True, errors="coerce"
    )
    return frame


def repeats(frame, keys):
    # Неполные ключи не позволяют надёжно установить совпадение.
    keys_only = frame[keys].dropna()
    extra = keys_only.duplicated()
    return {
        "groups": len(keys_only.loc[extra].drop_duplicates()),
        "extra_rows": int(extra.sum()),
    }


def describe_frame(frame):
    stats = {}
    for col in NUMERIC:
        finite = frame.loc[np.isfinite(frame[col]), col]
        stats[col] = {
            key: float(value) if np.isfinite(value) else None
            for key, value in finite.describe().items()
        }
        stats[col]["nonfinite_or_invalid"] = len(frame) - len(finite)
    dates = frame["posting_date"].dropna()
    return {
        "numeric": stats,
        "missing": frame.isna().sum().to_dict(),
        "posting_date_utc": {
            "min": dates.min().isoformat() if len(dates) else None,
            "max": dates.max().isoformat() if len(dates) else None,
        },
        "duplicates": {
            "id": repeats(frame, ["id"]),
            "VIN": repeats(frame, ["VIN"]),
            "vehicle": repeats(frame, VEHICLE_KEY),
        },
    }


def prepare_data(raw):
    raw = raw[COLUMNS].reset_index(drop=True)
    exact = raw.duplicated()
    frame = normalize(raw)
    before = describe_frame(frame)
    before["duplicates"]["exact_extra_rows"] = int(exact.sum())
    removed = {}

    def discard(stage, mask):
        nonlocal frame
        removed[stage] = int(mask.sum())
        frame = frame.loc[~mask].copy()

    discard("exact_duplicates", exact)
    for col, bounds in [
        ("price", PRICE_RANGE), ("year", YEAR_RANGE), ("odometer", ODOMETER_RANGE)
    ]:
        discard(f"{col}_invalid", ~np.isfinite(frame[col]))
        if col == "year":
            discard("year_fractional", frame[col] % 1 != 0)
        discard(f"{col}_out_of_range", ~frame[col].between(*bounds))
    frame["year"] = frame["year"].astype(int)
    for col in REQUIRED:
        discard(f"{col}_missing", frame[col].isna())

    # Среди допустимых строк приоритет у свежей даты, затем у исходного порядка.
    dated = frame.loc[frame["id"].notna()].sort_values(
        "posting_date", ascending=False, kind="stable", na_position="last"
    )
    older = dated.index[dated["id"].duplicated()]
    discard("repeated_id", frame.index.isin(older))
    frame[CATEGORIES] = frame[CATEGORIES].fillna("unknown")
    after = describe_frame(frame)
    after["duplicates"]["exact_extra_rows"] = int(frame.duplicated().sum())
    return frame, {
        "initial_rows": len(raw),
        "removed": removed,
        "final_rows": len(frame),
        "retained_percent": round(100 * len(frame) / len(raw), 4) if len(raw) else None,
        "vehicle_key": VEHICLE_KEY,
        "before": before,
        "after": after,
    }


def main():
    start = time.perf_counter()
    clean, report = prepare_data(read_data(SOURCE))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    clean.to_csv(OUTPUT, index=False)
    report["elapsed_seconds"] = round(time.perf_counter() - start, 3)
    message = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    REPORT.write_text(message + "\n", encoding="utf-8")
    print(message)


if __name__ == "__main__":
    main()
