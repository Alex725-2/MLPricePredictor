TARGET = "price"
NUMERIC_FEATURES = ["year", "odometer"]
CATEGORICAL_FEATURES = [
    "manufacturer", "model", "condition", "cylinders", "fuel", "transmission",
    "drive", "type", "paint_color", "title_status", "state",
]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
SERVICE_COLUMNS = ["id", "VIN", "posting_date"]
