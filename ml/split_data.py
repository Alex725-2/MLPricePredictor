import json
import time
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupShuffleSplit

from ml.features import CATEGORICAL_FEATURES, FEATURES, NUMERIC_FEATURES, SERVICE_COLUMNS, TARGET
from ml.prepare_data import VEHICLE_KEY

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed"
RANDOM_STATE = 42


def classify_vin(values):
    vin = values.astype("string").fillna("").str.strip().str.upper()
    missing = vin.eq("")
    length = vin.str.len().eq(17)
    valid = vin.str.fullmatch("[A-HJ-NPR-Z0-9]{17}")
    placeholder = valid & (
        vin.str.fullmatch(r"(.)\1{16}|0{6}.*|X{6}.*|.*X{6}|12345678901234567")
    )
    usable = vin.where(valid & ~placeholder)
    return usable, {
        "usable": int(usable.count()),
        "unique_usable": int(usable.nunique()),
        "missing": int(missing.sum()),
        "invalid": int((~missing & usable.isna()).sum()),
        "wrong_length": int((~missing & ~length).sum()),
        "invalid_characters_at_length_17": int((length & ~valid).sum()),
        "placeholders": int(placeholder.sum()),
    }


def connected_groups(keys, vins):
    # Вершины — уникальные наборы характеристик. Каждый VIN связывает все свои вершины.
    parent = list(range(len(keys)))

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    first = {}
    for key, vin in zip(keys, vins):
        if pd.notna(vin):
            parent[find(key)] = find(first.setdefault(vin, key))
    return np.array([find(key) for key in keys])


def group_stats(groups):
    sizes = pd.Series(groups).value_counts()
    return {
        "count": len(sizes), "max": int(sizes.max()), "mean": float(sizes.mean()),
        "median": float(sizes.median()), "p99": float(sizes.quantile(.99)),
        "size_histogram": {str(k): int(v) for k, v in sizes.value_counts().sort_index().items()},
    }


def split_data(frame):
    if frame.id.isna().any() or frame.id.eq("").any() or not frame.id.is_unique:
        raise ValueError("Для аудита нужны уникальные непустые ID")
    vins, stats = classify_vin(frame.VIN)
    keys = frame.groupby(VEHICLE_KEY, sort=False, dropna=False).ngroup().to_numpy()
    groups = connected_groups(keys, vins)
    outer = GroupShuffleSplit(n_splits=1, test_size=.30, random_state=RANDOM_STATE)
    inner = GroupShuffleSplit(n_splits=1, test_size=.50, random_state=RANDOM_STATE)
    train, rest = next(outer.split(frame, groups=groups))
    validation, test = next(inner.split(rest, groups=groups[rest]))
    parts = {"train": train, "validation": rest[validation], "test": rest[test]}
    if not np.array_equal(np.sort(np.concatenate(list(parts.values()))), np.arange(len(frame))):
        raise ValueError("Нарушена полнота разделения")

    audit = {}
    for name, idx in parts.items():
        audit[name] = {
            "id": set(frame.id.iloc[idx]), "usable_vin": set(vins.iloc[idx].dropna()),
            "vehicle_key": set(keys[idx]), "group": set(groups[idx]),
        }
    checks = {}
    for a, b in combinations(parts, 2):
        counts = {k: len(v & audit[b][k]) for k, v in audit[a].items()}
        if any(counts.values()):
            raise ValueError(f"Пересечение {a} и {b}: {counts}")
        checks[f"{a}_{b}"] = counts
    report = {
        "random_state": RANDOM_STATE, "total_rows": len(frame), "vin": stats,
        "groups": group_stats(groups), "intersections": checks, "splits": {},
    }
    for name, idx in parts.items():
        part = frame.iloc[idx]
        categories = {}
        for col in CATEGORICAL_FEATURES:
            counts = part[col].value_counts()
            categories[col] = {
                "unique": len(counts), "unknown": int(part[col].eq("unknown").sum()),
                "most_frequent_count": int(counts.max()),
                "unseen_in_train": len(set(counts.index) - set(frame[col].iloc[train])),
            }
        report["splits"][name] = {
            "rows": len(idx), "percent": round(100 * len(idx) / len(frame), 4),
            "groups": group_stats(groups[idx]), "vin": classify_vin(part.VIN)[1],
            "numeric": part[[TARGET] + NUMERIC_FEATURES].describe().replace(
                [np.inf, -np.inf, np.nan], None
            ).to_dict(),
            "categorical": categories,
        }
    return parts, report


def analytics(frame):
    def summarize(key):
        table = frame.groupby(key, observed=False)[TARGET].agg(["size", "median"])
        return [
            {"label": str(label), "count": int(row["size"]),
             "median_price": None if pd.isna(row["median"]) else float(row["median"])}
            for label, row in table.iterrows()
        ]

    def ranges(col, edges):
        labels = [f"[{a}, {b})" for a, b in zip(edges, edges[1:])] + [f"{edges[-1]}+"]
        return summarize(pd.cut(frame[col], edges + [np.inf], right=False, labels=labels))

    makers = sorted(summarize("manufacturer"), key=lambda row: -row["count"])
    return {
        "total_rows": len(frame),
        "price_usd": ranges(TARGET, [0, 5000, 10000, 15000, 20000, 30000, 40000, 50000, 75000]),
        "year": summarize("year"),
        "odometer_miles": ranges("odometer", [0, 25000, 50000, 75000, 100000, 150000, 200000, 300000]),
        "top_20_manufacturers": makers[:20], "manufacturers": makers,
        "unknown": frame[CATEGORICAL_FEATURES].eq("unknown").sum().to_dict(),
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def main():
    start = time.perf_counter()
    # Сохраняем исходную запись всех полей, включая точность чисел и регистр VIN.
    raw = pd.read_csv(DATA / "vehicles_clean.csv", dtype=str, keep_default_na=False)
    if sorted(raw.columns) != sorted(FEATURES + SERVICE_COLUMNS + [TARGET]):
        raise ValueError("Неверная схема очищенного CSV")
    frame = raw.copy()
    for col in NUMERIC_FEATURES + [TARGET]:
        frame[col] = pd.to_numeric(frame[col])
    parts, report = split_data(frame)
    for name, idx in parts.items():
        path = DATA / f"{name}.csv"
        expected = raw.iloc[idx].reset_index(drop=True)
        expected.to_csv(path, index=False)
        if not pd.read_csv(path, dtype=str, keep_default_na=False).equals(expected):
            raise ValueError(f"Ошибка проверки {path.name}")
        print(name, len(idx))
    report["csv_roundtrip_verified"] = True
    write_json(ROOT / "docs/dataset_analytics.json", analytics(frame))
    report["elapsed_seconds"] = round(time.perf_counter() - start, 3)
    write_json(ROOT / "docs/dataset_split_report.json", report)
    print(report["intersections"], report["elapsed_seconds"])


if __name__ == "__main__":
    main()
