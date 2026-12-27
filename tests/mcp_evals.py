"""Воспроизводимые проверки агента через HTTP API с реальной локальной моделью."""

import argparse
import json
import re
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Case:
    message: str
    tools: tuple[str, ...]
    answer_patterns: tuple[str, ...] = ()


CASES = {
    "multi": Case(
        "Сначала сравни обученные модели по test MAE. Только после результата узнай число строк в датасете. "
        "Вызови эти два инструмента раздельно, затем коротко сообщи лидера и точное число строк.",
        ("compare_models", "get_dataset_statistics"),
        ("catboost", r"254[\s\u00a0\u202f,.]?375"),
    ),
    "prediction": Case(
        "Оцени Toyota Camry 2018 года, пробег 75000 миль. Укажи валюту.",
        ("predict_car_price",),
        ("usd|доллар|\\$",),
    ),
    "missing": Case(
        "Оцени стоимость Toyota Camry 2018 года. Я не указал пробег. Не предполагай его.",
        (),
        ("пробег|миль|odometer|mileage",),
    ),
    "no-tool": Case("Поздоровайся одним коротким предложением.", ()),
}


def check(case_id, case, response, mode):
    errors = []
    steps = response.get("steps", [])
    answer = response.get("answer", "")
    names = [step["name"] for step in steps]
    if response.get("error"):
        errors.append(response["error"])
    if response.get("mode") != mode:
        errors.append(f"Ожидался режим {mode}, получен {response.get('mode')}")
    if len(names) != len(case.tools) or set(names) != set(case.tools):
        errors.append(f"Ожидались инструменты {case.tools}, наблюдались {names}")
    if any(step.get("is_error") or not step.get("result") for step in steps):
        errors.append("Есть вызовы без фактического результата")
    if not answer or any(not re.search(pattern, answer, re.IGNORECASE) for pattern in case.answer_patterns):
        errors.append("Ответ не удовлетворяет критериям сценария")
    if case_id == "prediction" and names == ["predict_car_price"]:
        args = steps[0]["arguments"]
        expected = {"manufacturer": "toyota", "model": "camry", "year": 2018, "odometer": 75000}
        actual = {key: args.get(key) for key in expected}
        for key in ("manufacturer", "model"):
            actual[key] = str(actual[key]).lower()
        if actual != expected:
            errors.append(f"Некорректные параметры прогноза: {actual}")
    if case_id == "multi" and set(names) == set(case.tools) and all(not row.get("is_error") for row in steps):
        if names != list(case.tools) or len({step.get("model_turn") for step in steps}) != len(case.tools):
            errors.append("Ожидались два последовательных решения модели в заданном порядке")
        results = {step["name"]: step["result"] for step in steps}
        if results["compare_models"].get("primary_model") != "catboost":
            errors.append("Не получена основная модель из MCP")
        if results["get_dataset_statistics"].get("dataset", {}).get("total_rows") != 254375:
            errors.append("Не получен фактический размер датасета из MCP")
    return {"case": case_id, "passed": not errors, "steps": names, "errors": errors,
            "duration_ms": response.get("duration_ms"), "answer": answer,
            "tool_arguments": [step.get("arguments") for step in steps],
            "model_turns": [step.get("model_turn") for step in steps]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765/api/v1/mcp/chat")
    parser.add_argument("--mode", choices=("native", "json_fallback"), default="native")
    parser.add_argument("case", nargs="*", choices=tuple(CASES), default=None)
    args = parser.parse_args()
    passed = True
    with httpx.Client(timeout=httpx.Timeout(675, connect=5), trust_env=False) as client:
        for case_id in args.case or CASES:
            case = CASES[case_id]
            try:
                response = client.post(args.url, json={"message": case.message, "history": []})
                response.raise_for_status()
                result = check(case_id, case, response.json(), args.mode)
            except (httpx.HTTPError, ValueError) as exc:
                result = {"case": case_id, "passed": False, "errors": [str(exc)]}
            print(json.dumps(result, ensure_ascii=True), flush=True)
            passed = passed and result["passed"]
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
