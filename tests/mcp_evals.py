"""Воспроизводимые проверки агента через HTTP API с реальной локальной моделью."""

import argparse
import json
import math
import re
from dataclasses import dataclass
from time import perf_counter

import httpx


@dataclass(frozen=True)
class Case:
    message: str
    tools: tuple[str, ...]
    answer_patterns: tuple[str, ...] = ()


CASES = {
    "single": Case(
        "Узнай точное число строк в датасете через инструмент статистики. Ответь коротко.",
        ("get_dataset_statistics",),
    ),
    "multi": Case(
        "Сначала сравни обученные модели по test MAE. Только после результата узнай число строк в датасете. "
        "Вызови эти два инструмента раздельно, затем коротко сообщи лидера и точное число строк.",
        ("compare_models", "get_dataset_statistics"),
    ),
    "prediction": Case(
        "Оцени Toyota Camry 2018 года, пробег 75000 миль. Укажи валюту.",
        ("predict_car_price",),
        (r"usd|доллар|\$",),
    ),
    "missing": Case(
        "Оцени стоимость Toyota Camry 2018 года. Я не указал пробег. Не предполагай его.",
        (),
        ("пробег|миль|odometer|mileage", r"\?|укаж|уточн|сообщ|подскаж|provide|tell me"),
    ),
    "no-tool": Case("Поздоровайся одним коротким предложением.", (), (r"привет|здравств|добрый|доброе|hello|^hi\b",)),
}


def numbers_in_answer(answer):
    numbers = []
    for match in re.finditer(r"(?<!\w)(?:\d{1,3}(?:[ ,.\u00a0\u202f]\d{3})+|\d+)(?:[,.]\d{1,2})?(?!\w)", answer):
        token = re.sub(r"[ \u00a0\u202f]", "", match[0])
        token = re.sub(r"[,.](?=\d{3}(?:\D|$))", "", token)
        numbers.append(float(token.replace(",", ".")))
    return numbers


def prediction_errors(step, answer):
    errors = []
    args = step["arguments"]
    expected = {"manufacturer": "toyota", "model": "camry", "year": 2018, "odometer": 75000}
    actual = {key: args.get(key) for key in expected}
    for key in ("manufacturer", "model"):
        actual[key] = str(actual[key]).lower()
    if actual != expected:
        errors.append(f"Некорректные параметры прогноза: {actual}")
    primary = next(
        (row for row in step["result"].get("predictions", []) if row.get("is_primary") and row.get("is_valid")),
        {},
    )
    price = primary.get("prediction_usd")
    if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
        errors.append("Основная модель MCP не вернула корректный прогноз в USD")
    elif not any(abs(value - price) <= 50 for value in numbers_in_answer(answer)):
        errors.append(f"В ответе нет цены из MCP с округлением до сотен USD ({price:.2f} USD)")
    return errors


def comparison_errors(steps, answer):
    errors = []
    turns = [step.get("model_turn") for step in steps]
    if any(type(turn) is not int or turn < 1 for turn in turns) or turns[0] >= turns[1]:
        errors.append("Ожидались два последовательных решения модели в разных раундах")
    ranking = steps[0]["result"].get("comparison", {}).get("test_mae_ranking", [])
    rows = steps[1]["result"].get("dataset", {}).get("total_rows")
    if not ranking or not re.search(
        r"\b" + r"[ _-]*".join(map(re.escape, ranking[0].split("_"))) + r"\b",
        answer, re.IGNORECASE,
    ):
        errors.append("В ответе нет лидера по фактическому test MAE из MCP")
    if type(rows) is not int or rows <= 0 or rows not in numbers_in_answer(answer):
        errors.append("В ответе нет точного числа строк из результата MCP")
    return errors


def check(case_id, case, response, mode):
    errors = []
    steps = response.get("steps", [])
    answer = response.get("answer", "")
    names = [step["name"] for step in steps]
    if response.get("error"):
        errors.append(response["error"])
    if response.get("mode") != mode:
        errors.append(f"Ожидался режим {mode}, получен {response.get('mode')}")
    if tuple(names) != case.tools:
        errors.append(f"Ожидались инструменты {case.tools}, наблюдались {names}")
    if any(step.get("is_error") or not step.get("result") for step in steps):
        errors.append("Есть вызовы без фактического результата")
    if not answer.strip() or any(not re.search(pattern, answer, re.IGNORECASE) for pattern in case.answer_patterns):
        errors.append("Ответ не удовлетворяет критериям сценария")
    if case_id == "no-tool" and len(answer) > 160:
        errors.append("Приветствие должно быть коротким")
    if tuple(names) == case.tools and all(not row.get("is_error") and row.get("result") for row in steps):
        if case_id == "prediction":
            errors.extend(prediction_errors(steps[0], answer))
        if case_id == "multi":
            errors.extend(comparison_errors(steps, answer))
        if case_id == "single":
            rows = steps[0]["result"].get("dataset", {}).get("total_rows")
            if type(rows) is not int or rows <= 0 or rows not in numbers_in_answer(answer):
                errors.append("В ответе нет точного числа строк из результата MCP")
    return {"case": case_id, "mode": response.get("mode"), "passed": not errors, "steps": names, "errors": errors,
            "duration_ms": response.get("duration_ms"), "answer": answer,
            "model_metrics": response.get("model_metrics", []),
            "tool_duration_ms": [step.get("duration_ms") for step in steps],
            "tool_arguments": [step.get("arguments") for step in steps],
            "model_turns": [step.get("model_turn") for step in steps]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765/api/v1/mcp/chat")
    parser.add_argument("--mode", choices=("native", "json_fallback"), default="native")
    parser.add_argument("--stream", action="store_true", help="Проверить чат через NDJSON")
    parser.add_argument("case", nargs="*", choices=tuple(CASES), default=None)
    args = parser.parse_args()
    passed = True
    with httpx.Client(timeout=httpx.Timeout(675, connect=5), trust_env=False) as client:
        for case_id in args.case or CASES:
            case = CASES[case_id]
            started = perf_counter()
            try:
                payload = {"message": case.message, "history": []}
                if args.stream:
                    events = []
                    with client.stream("POST", args.url, json=payload,
                                       headers={"Accept": "application/x-ndjson"}) as response:
                        response.raise_for_status()
                        for line in response.iter_lines():
                            event = json.loads(line)
                            if event["kind"] == "error":
                                raise ValueError(event["detail"])
                            if event["kind"] == "progress":
                                events.append({**event, "received_ms": round((perf_counter() - started) * 1000)})
                            if event["kind"] == "result":
                                result = check(case_id, case, event["result"], args.mode)
                                result["progress"] = events
                                tool_events = [(row["phase"], row.get("name"), row["model_turn"]) for row in events
                                               if row["phase"] in ("tool", "tool_result")]
                                expected = [(phase, step["name"], step["model_turn"])
                                            for step in event["result"]["steps"] for phase in ("tool", "tool_result")]
                                if (not events or events[0]["phase"] != "model" or events[-1]["phase"] != "answer"
                                        or tool_events != expected):
                                    result["errors"].append("Последовательность событий не соответствует результату")
                                    result["passed"] = False
                                break
                        else:
                            raise ValueError("Поток NDJSON завершился без результата")
                else:
                    response = client.post(args.url, json=payload)
                    response.raise_for_status()
                    result = check(case_id, case, response.json(), args.mode)
            except (httpx.HTTPError, ValueError) as exc:
                result = {"case": case_id, "passed": False, "errors": [str(exc)]}
            result["client_wall_ms"] = round((perf_counter() - started) * 1000)
            print(json.dumps(result, ensure_ascii=True), flush=True)
            passed = passed and result["passed"]
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
