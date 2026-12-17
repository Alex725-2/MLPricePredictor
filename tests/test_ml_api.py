import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from fastapi.testclient import TestClient

from ml.features import FEATURES
from ml.evaluate_models import FILES, PRIMARY

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml-api"))
from app.main import create_app
from app.services.model_service import startup

PREFIX = "/api/v1/"
CAR = dict(year=2015, odometer=145400, manufacturer=" Toyota ", model=" CAMRY ")


class FakeModel:
    def __init__(self, value):
        self.value = value

    def predict(self, data, **kwargs):
        return np.full(data.shape[0], self.value)


def fake_service():
    # Только версионируемые отчёты и имитация прогнозов, без локальных моделей и CSV.
    from app.services.model_service import Service
    from app.services.report_service import load_reports
    from app.schemas import ModelInfo
    from app.config import ALGORITHMS

    reports = load_reports()
    models = {key: FakeModel(i + 1000.) for i, key in enumerate(FILES)}
    catalog = [ModelInfo(model_id=k, model_name=v[0], version="test", algorithm=v[1],
                         purpose=v[2], is_primary=k == PRIMARY, available=True,
                         bytes=1, load_seconds=0.) for k, v in ALGORITHMS.items()]
    return Service(reports, models, catalog)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ml.train_catboost import metadata
        cls.meta = patch("app.services.report_service.read_metadata",
                         return_value=json.loads(json.dumps(metadata())))
        cls.meta.start()
        cls.addClassCleanup(cls.meta.stop)
        cls.service = fake_service()
        cls.loader = Mock(return_value=cls.service)
        cls.app = create_app(cls.loader)
        cls.client = cls.enterClassContext(TestClient(cls.app))

    def post(self, **changes):
        return self.client.post(PREFIX + "predict", json={**CAR, **changes})

    def test_lifespan(self):
        loader = Mock(return_value=self.service)
        app = create_app(loader)
        with TestClient(app) as client:
            for path in ("/health", "/ready", PREFIX + "models", PREFIX + "models"):
                self.assertEqual(client.get(path).status_code, 200)
            self.assertEqual(len(client.get(PREFIX + "models").json()), 4)
            self.assertIs(app.state.service, self.service)
            loader.assert_called_once()
        self.assertIsNone(app.state.service)

    def test_unavailable(self):
        with TestClient(create_app(Mock(side_effect=RuntimeError("secret")))) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/ready").status_code, 503)
            result = client.post(PREFIX + "predict", json=CAR)
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("secret", result.text)

    def test_integrity_before_load(self):
        with (patch("app.services.model_service.load_reports", return_value=self.service.reports),
              patch("app.services.model_service.FILES", {}),
              patch("app.services.model_service.load_models") as loader):
            with self.assertRaises(ValueError):
                startup()
            loader.assert_not_called()

    def test_contract(self):
        data = self.client.get(PREFIX + "features").json()
        self.assertEqual([x["name"] for x in data], FEATURES)
        self.assertEqual({x["name"] for x in data if x["required"]}, set(CAR))
        self.assertIn("toyota", data[2]["categories"])

    def test_single(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["request_id"], response.headers["X-Request-ID"])
        self.assertNotEqual(result["request_id"], self.post().json()["request_id"])
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["primary_model"], PRIMARY)
        self.assertEqual(result["features"]["manufacturer"], "toyota")
        self.assertEqual(result["features"]["model"], "camry")
        self.assertEqual(result["features"]["state"], "unknown")
        self.assertEqual([item["model_id"] for item in result["predictions"]], list(FILES))
        self.assertEqual(result["predictions"][-1]["prediction_usd"], 1003.)

    def test_unknown(self):
        data = self.post(manufacturer="New Brand", state=None, fuel="  ", model=" NEW ").json()
        self.assertEqual(data["features"]["model"], "new")
        self.assertEqual(data["features"]["fuel"], "unknown")
        self.assertEqual(data["features"]["state"], "unknown")
        self.assertTrue(data["warnings"])

    def test_batch(self):
        url = PREFIX + "predict/batch"
        result = self.client.post(url, json={"vehicles": [CAR, dict(CAR, year=2020)]}).json()
        self.assertEqual(result["results"][0]["predictions"], self.post().json()["predictions"])
        self.assertEqual(result["results"][1]["features"]["year"], 2020)
        for size, code in ((0, 422), (100, 200), (101, 422)):
            self.assertEqual(self.client.post(url, json={"vehicles": [CAR]*size}).status_code, code)

    def test_boundaries(self):
        for year, miles in ((1990, 1), (2027, 500000)):
            self.assertEqual(self.post(year=year, odometer=miles).status_code, 200)
        for field, values in {"year": [1989, 2028, 2015., "2015", True],
                              "odometer": [0, 500001, False, "45"],
                              "model": ["", "  ", 12, "a"*129], "manufacturer": [" ", None],
                              "state": [False, {}, "a"*129]}.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertEqual(self.post(**{field: value}).status_code, 422)

    def test_missing_and_extra(self):
        for key in CAR:
            vehicle = CAR.copy()
            del vehicle[key]
            self.assertEqual(self.client.post(PREFIX + "predict", json=vehicle).status_code, 422)
        for key in ("price", "id", "VIN", "posting_date", "path"):
            self.assertEqual(self.post(**{key: "x"}).status_code, 422)

    def test_nonfinite_input(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            response = self.client.post(PREFIX + "predict", content=json.dumps(dict(CAR, odometer=value)),
                                        headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 422)
            json.loads(response.content, parse_constant=self.fail)

    def test_nonpositive(self):
        for value in (-100, 0):
            with patch.dict(self.service.models, {PRIMARY: FakeModel(value)}):
                data = self.post().json()
                primary = next(p for p in data["predictions"] if p["is_primary"])
                self.assertFalse(primary["is_valid"])
                self.assertEqual(primary["raw_prediction_usd"], value)
                self.assertIsNone(primary["prediction_usd"])
                self.assertIn(primary["warning"], data["warnings"])

    def test_model_failure(self):
        broken = Mock()
        broken.predict.side_effect = ValueError("private-path")
        for model in (broken, FakeModel(np.nan), FakeModel(np.inf)):
            with patch.dict(self.service.models, {PRIMARY: model}):
                response = self.post()
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.json()["model_id"], PRIMARY)
                self.assertNotIn("private-path", response.text)
                json.loads(response.content, parse_constant=self.fail)

    def test_reports(self):
        for path, key in (("metrics", "metrics"), ("analytics", "test_errors"),
                          ("training-history", "history"), ("feature-importance", "catboost"),
                          ("examples", "rows")):
            response = self.client.get(PREFIX + path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(key, json.loads(response.content, parse_constant=self.fail))

    def test_cors(self):
        with patch("app.main.ORIGINS", ["https://client.example"]):
            with TestClient(create_app(lambda: self.service)) as client:
                for origin in ("https://client.example", "https://other.example"):
                    response = client.get("/health", headers={"Origin": origin})
                    allowed = response.headers.get("access-control-allow-origin")
                    self.assertEqual(allowed, origin if origin == "https://client.example" else None)

    def test_docs(self):
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 200)
        schema = self.client.get("/openapi.json").json()
        self.assertIn(PREFIX + "predict/batch", schema["paths"])
        self.assertEqual(set(schema["components"]["schemas"]["Vehicle"]["properties"]), set(FEATURES))

