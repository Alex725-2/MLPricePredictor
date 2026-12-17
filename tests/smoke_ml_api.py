"""Интеграционная проверка из корня проекта через python -m tests.smoke_ml_api."""

import json
import math
import os
import platform
import signal
import socket
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

import httpx

from ml.evaluate_models import DOCS, FILES, hashes, read_report, write_json

HOST = "127.0.0.1"
PREFIX = "/api/v1/"


def check(client: httpx.Client, report: dict, examples: list[dict]) -> None:
    def request(path: str, payload: dict | None = None) -> dict | list:
        start = time.perf_counter()
        response = client.get(path) if payload is None else client.post(path, json=payload)
        response.raise_for_status()
        report["http"][path] = {"status": response.status_code,
                                "elapsed_ms": (time.perf_counter() - start) * 1000}
        if path in ("/docs", "/redoc"):
            assert "text/html" in response.headers["content-type"]
            return {}
        return json.loads(response.content, parse_constant=reject_constant)

    assert request("/health")["status"] == "ok"
    assert request("/ready")["status"] == "ready"
    for path in ("/docs", "/redoc", "/openapi.json"):
        request(path)
    report["models"] = request(PREFIX + "models")
    assert len(report["models"]) == 4
    assert len(request(PREFIX + "features")) == 13
    assert request(PREFIX + "metrics")["primary_model"] == "catboost"
    assert len(request(PREFIX + "analytics")["test_actual_vs_predicted"]) == 300
    assert request(PREFIX + "training-history")["tree_count"] == 998
    assert "catboost" in request(PREFIX + "feature-importance")
    assert request(PREFIX + "examples")["rows"] == examples
    vehicles = [row["features"] for row in examples]
    single = request(PREFIX + "predict", vehicles[0])
    batch = request(PREFIX + "predict/batch", {"vehicles": vehicles})
    report["single_request"] = vehicles[0]
    report["single_response"] = single
    report["batch_prediction_ms"] = batch["prediction_ms"]
    report["batch_predictions_usd"] = []
    differences = []
    for expected, result in zip(examples, batch["results"], strict=True):
        assert result["features"] == expected["features"]
        values = {item["model_id"]: item["raw_prediction_usd"] for item in result["predictions"]}
        assert set(values) == set(FILES)
        for key, value in values.items():
            differences.append(abs(value - expected[key]))
            assert math.isclose(value, expected[key], rel_tol=1e-9, abs_tol=1e-6)
        report["batch_predictions_usd"].append(values)
    for item in single["predictions"]:
        assert math.isclose(item["raw_prediction_usd"], examples[0][item["model_id"]],
                            rel_tol=1e-9, abs_tol=1e-6)
    report["comparison"] = {"abs_tol_usd": 1e-6, "rel_tol": 1e-9, "count": len(differences),
                            "max_abs_diff_usd": max(differences)}
    invalid = client.post(PREFIX + "predict", json={**vehicles[0], "price": 1})
    assert invalid.status_code == 422
    report["invalid_input_status"] = invalid.status_code


def reject_constant(value: str) -> None:
    raise ValueError(value)


def main() -> None:
    if not __debug__:
        raise RuntimeError("Проверки требуют включённых assert")
    comparison = read_report("model_comparison")
    before = hashes(FILES)
    assert before == comparison["sha256"]["after"]
    with socket.socket() as sock:
        try:
            sock.bind((HOST, 8000))
        except OSError:
            sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "ml-api",
               "--host", HOST, "--port", str(port)]
    report = {"port": port, "http": {}, "versions": {"python": platform.python_version(), **{
        key: version(key) for key in ("fastapi", "uvicorn", "starlette", "pydantic", "httpx",
                                     "numpy", "pandas", "joblib", "scikit-learn", "scipy", "catboost")
    }}}
    log = Path(".tmp/ml-api-smoke.log")
    with log.open("wb") as stream:
        start = time.perf_counter()
        process = subprocess.Popen(command, stdout=stream, stderr=stream,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        try:
            with httpx.Client(base_url=f"http://{HOST}:{port}", trust_env=False, timeout=15) as client:
                while process.poll() is None and time.perf_counter() - start < 90:
                    try:
                        response = client.get("/ready")
                        response.raise_for_status()
                        break
                    except httpx.ConnectError:
                        time.sleep(.1)
                else:
                    raise RuntimeError("Сервис не запустился")
                report["process_to_ready_seconds"] = time.perf_counter() - start
                check(client, report, comparison["previous_examples"]["rows"])
        finally:
            if process.poll() is None:
                process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
                process.wait(timeout=30)
    events = [json.loads(line[line.index("{"):]) for line in log.read_text("utf-8").splitlines()
              if '{"event":' in line]
    report["lifespan_seconds"] = next(e["startup_seconds"] for e in events if e["event"] == "ready")
    report["shutdown_verified"] = any(e["event"] == "stopped" for e in events)
    assert report["shutdown_verified"]
    assert before == hashes(FILES)
    report["unchanged_sha256"] = before
    write_json(DOCS / "ml_api_report.json", report)
    print(report["comparison"], report["process_to_ready_seconds"], report["shutdown_verified"])


if __name__ == "__main__":
    main()
