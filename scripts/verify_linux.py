"""Ручная проверка уже работающего изолированного стенда Linux. Контейнеры не меняются."""
import argparse
import concurrent.futures
import json
import math
import re
import subprocess
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
VERIFY = """
import hashlib, json, pathlib, sys
files = json.load(sys.stdin)["files"]
if len(files) != 5:
    sys.exit("Нужны пять файлов")
for f in files:
    p = pathlib.Path("/app/models") / f["name"]
    if p.is_symlink() or p.parent != pathlib.Path("/app/models") or p.stat().st_size != f["bytes"]:
        sys.exit("Неверный файл " + f["name"])
    if hashlib.file_digest(p.open("rb"), "sha256").hexdigest() != f["sha256"]:
        sys.exit("Неверная сумма " + f["name"])
    print(p.name, "OK")
"""


def require(value, message):
    if not value:
        raise RuntimeError(message)


def compare(row, ref):
    predictions = row["predictions"]
    expected = {"dummy_regressor", "linear_regression", "random_forest", "catboost"}
    require(len(predictions) == 4 and {v["model_id"] for v in predictions} == expected,
            "Неполный набор прогнозов")
    for v in predictions:
        key = v["model_id"]
        raw = v["raw_prediction_usd"]
        require(v["is_primary"] == (key == "catboost") and math.isfinite(raw)
                and math.isclose(raw, ref[key], rel_tol=1e-9, abs_tol=1e-6), f"Расхождение {key}")
        require(v["is_valid"] == (raw > 0) and v["prediction_usd"] == (raw if raw > 0 else None),
                f"Некорректная публичная цена {key}")


@contextmanager
def observe(groups, phase):
    if not groups:
        yield
        return
    stop = threading.Event()
    peaks = {}
    samples = 0

    def sample():
        nonlocal samples
        for name, group in groups.items():
            current = int((group / "memory.current").read_text())
            peaks[name] = max(peaks.get(name, 0), current)
        samples += 1

    def monitor():
        while not stop.wait(0.02):
            sample()

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        sample()
        future = pool.submit(monitor)
        try:
            yield
        finally:
            stop.set()
            future.result()
            sample()
            print(phase, "замеров", samples, "максимумы memory.current, МиБ",
                  {name: round(value / 2**20, 2) for name, value in peaks.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default="deploy/.env")
    parser.add_argument("--revision", help="Полный SHA для релиза без каталога .git")
    parser.add_argument("--profile", choices=["deploy/compose.fornex.json", "deploy/compose.fornex-compact.json"],
                        help="Файл ограничений Compose из проверенного релиза")
    parser.add_argument("--digests", help="Файл compose.digests.json из артефакта CI")
    parser.add_argument("--check-limits", action="store_true", help="Нагрузочная проверка 413 и 429")
    args = parser.parse_args()
    dc = ["docker", "compose", "--env-file", args.env_file, "-f", "deploy/compose.ghcr.yaml"]
    if args.profile:
        release = ROOT / "manifest.json"
        if release.exists():
            selected = json.loads(release.read_bytes()).get("profile", "fornex")
            require(args.profile == f"deploy/compose.{selected}.json", "Профиль не соответствует релизу")
        print("Проверка с профилем", args.profile)
        dc += ["-f", args.profile]
    if args.digests:
        dc += ["-f", args.digests]

    def run(*cmd, data=None):
        return subprocess.check_output(cmd, cwd=ROOT, input=data, text=True, timeout=90).strip()

    manifest = (ROOT / "deploy/models.json").read_text(encoding="utf-8")
    print(run(*dc, "exec", "-T", "ml", "python", "-c", VERIFY, data=manifest))
    ids = []
    groups = {}
    sha = args.revision or run("git", "rev-parse", "HEAD")
    require(re.fullmatch("[0-9a-f]{40}", sha), "Неверный SHA релиза")
    for name in ("ml", "backend", "frontend"):
        cid = run(*dc, "ps", "-q", name)
        require(bool(cid), f"Нет контейнера {name}")
        require(run("docker", "inspect", "-f", "{{.State.Health.Status}}", cid) == "healthy", name)
        require(run("docker", "inspect", "-f", '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                    cid) == sha, f"Неверная версия {name}")
        ids.append(cid)
        if args.profile:
            pid = int(run("docker", "inspect", "-f", "{{.State.Pid}}", cid))
            lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
            rel = next(line[4:] for line in lines if line.startswith("0::/"))
            require(rel, "Не найдена cgroup сервиса " + name)
            groups[name] = Path("/sys/fs/cgroup") / rel

    def usage():
        print(run("docker", "stats", "--no-stream", "--format",
                  "{{.Name}} CPU {{.CPUPerc}} RAM {{.MemUsage}}", *ids))

    address = run(*dc, "port", "frontend", "8080")
    require(re.fullmatch(r"127\.0\.0\.1:[0-9]+", address), "Нужна публикация только на loopback")

    def http(path, body=None, statuses=(200,)):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = Request("http://" + address + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=95) as r:
                code, payload = r.status, r.read()
        except HTTPError as exc:
            code, payload = exc.code, exc.read()
        require(code in statuses, f"{path} вернул HTTP {code}")
        return code, payload

    def api(path, body=None):
        return json.loads(http(path, body)[1])

    usage()
    for path, state in (("/health", "ok"), ("/ready", "ready")):
        require(api(path)["status"] == state, path)
    page = http("/")[1]
    require(b'id="root"' in page and http("/guide?topic=method")[1] == page, "Маршрутизация React")
    models = api("/api/v1/models")
    require(len(models) == 4 and all(m["available"] for m in models), "Каталог моделей")
    config = json.loads(run(*dc, "config", "--format", "json"))
    swagger = config["services"]["backend"]["environment"]["Swagger__Enabled"].lower() == "true"
    for path in ("/swagger/index.html", "/swagger/v1/swagger.json"):
        http(path, statuses=(200,) if swagger else (404,))
    report = json.loads((ROOT / "docs/model_comparison_report.json").read_text(encoding="utf-8"))
    refs = report["previous_examples"]["rows"]
    require(len(refs) == 6, "Нужно шесть примеров")
    vehicles = [r["features"] for r in refs]
    with observe(groups, "Одиночные прогнозы"):
        for v, ref in zip(vehicles, refs, strict=True):
            compare(api("/api/v1/predict", v), ref)
            time.sleep(0.25)
    with observe(groups, "Пакет из шести"):
        batch = api("/api/v1/predict/batch", {"vehicles": vehicles})
    for row, ref in zip(batch["results"], refs, strict=True):
        compare(row, ref)
    require(api("/api/v1/history?page=1&page_size=10")["items"], "Пустая история")
    print("Сверены 24 прогноза в каждом режиме. Swagger включён:", swagger)
    usage()
    if args.check_limits:
        time.sleep(3)
        http("/api/v1/predict", b"x" * (2 * 1024 * 1024 + 1), (413,))
        # Невалидные запросы проходят через ограничитель, но не вызывают модели.
        def probe(_):
            return http("/api/v1/predict", {}, (422, 429))[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(probe, range(25)))
        require(429 in codes, "Ограничитель не вернул 429")
        print("Получены HTTP 413 и 429")


if __name__ == "__main__":
    main()
