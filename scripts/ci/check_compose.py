"""Сверка обеих конфигураций после разрешения параметров Docker Compose."""
import json
import os
import subprocess
from pathlib import Path


def config(filename, *extra):
    args = ["docker", "compose", "-f", "deploy/" + filename, *extra, "config", "--format", "json"]
    return json.loads(subprocess.check_output(args))


def check(source, release):
    if set(source["services"]) != {"ml", "backend", "frontend"}:
        raise ValueError("Неверный состав приложения")
    if not source["networks"]["private"]["internal"]:
        raise ValueError("Внутренняя сеть не изолирована")
    for name, svc in source["services"].items():
        build = svc.pop("build")
        if not (Path(build["context"]) / build["dockerfile"]).is_file():
            raise ValueError(build)
        image = release["services"][name].pop("image")
        if image != f"ghcr.io/alex725-2/mlpricepredictor-{name}:{os.environ['IMAGE_SHA']}":
            raise ValueError(image)
        ports = svc.get("ports", [])
        if name == "frontend":
            if len(ports) != 1 or ports[0]["host_ip"] != "127.0.0.1" or ports[0]["target"] != 8080:
                raise ValueError(ports)
        elif ports:
            raise ValueError("Обнаружена публикация внутреннего порта")
    mount, = source["services"]["ml"]["volumes"]
    if (mount["type"] != "bind" or mount["target"] != "/app/models" or not mount["read_only"]
            or mount["source"] != os.environ["MODEL_DIR"]):
        raise ValueError(mount)
    if source != release:
        raise ValueError("Конфигурации расходятся помимо источника образов")


if __name__ == "__main__":
    check(config("compose.yaml"), config("compose.ghcr.yaml"))
    profile = "deploy/compose.fornex.json"
    expected = json.loads(Path(profile).read_text())["services"]
    merged = config("compose.ghcr.yaml", "-f", profile)["services"]
    for service, limits in expected.items():
        for key in ("mem_limit", "memswap_limit", "cpus"):
            if float(merged[service][key]) != limits[key]:
                raise ValueError(f"{service}: {key}")
        for key, value in limits.get("environment", {}).items():
            if merged[service]["environment"].get(key) != value:
                raise ValueError(f"{service}: {key}")
