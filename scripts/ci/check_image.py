"""Проверки итогового образа и слоёв из docker image save."""
import json
import subprocess
import sys
import tarfile
from pathlib import PurePosixPath, Path


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def check_layers(archive):
    forbidden = {f["name"] for f in json.loads(Path("deploy/models.json").read_text("utf8"))["files"]}
    forbidden.update({"catboost_history.joblib", "vehicles.csv", "vehicles_clean.csv",
                      "train.csv", "validation.csv", "test.csv"})
    with tarfile.open(archive) as outer:
        manifest, = json.load(outer.extractfile("manifest.json"))
        if not manifest["Layers"]:
            raise ValueError("Нет слоёв для проверки")
        for layer in manifest["Layers"]:
            with tarfile.open(fileobj=outer.extractfile(layer), mode="r|*") as inner:
                for entry in inner:
                    path = PurePosixPath(entry.name)
                    # В пакетах Scikit-learn и Matplotlib есть собственные учебные CSV.
                    if path.name in forbidden or (
                        "site-packages" not in path.parts and
                        path.suffix.lower() in {".cbm", ".joblib", ".csv", ".parquet", ".feather"}
                    ):
                        raise ValueError(f"Недопустимый файл в слое {layer}: {path}")


def main(service, image, archive):
    info, = json.loads(docker("image", "inspect", image))
    if (info["Os"], info["Architecture"]) != ("linux", "amd64"):
        raise ValueError("Неожиданная платформа")
    if not info["Config"].get("Healthcheck", {}).get("Test"):
        raise ValueError("Нет проверки состояния")
    if not info["Config"].get("User") or int(docker("run", "--rm", "--entrypoint", "id", image, "-u")) == 0:
        raise ValueError("Запуск от root")
    if service == "ml":
        print(docker("run", "--rm", image, "python", "-m", "pip", "check"))
        docker("run", "--rm", image, "python", "-c",
               "import sys; sys.path.insert(0,'ml-api'); import catboost, sklearn, numpy, scipy, "
               "pandas, joblib, fastapi, uvicorn, app.main")
    elif service == "frontend":
        docker("run", "--rm", image, "-t")
        docker("run", "--rm", "--entrypoint", "sh", image, "-ec",
               "test -s /srv/frontend/index.html && test -d /srv/frontend/assets")
    elif service == "backend":
        docker("run", "--rm", "--entrypoint", "sh", image, "-ec",
               "test -s /app/MLPricePredictor.Api.dll && command -v curl")
    elif service == "mcp":
        print(docker("run", "--rm", "--read-only", "--network", "none", image, "python", "-m", "pip", "check"))
        docker("run", "--rm", "--read-only", "--network", "none", image, "python", "-c",
               "import mcp_demo.server, mcp_demo.client, mcp_demo.gateway, mcp_demo.agent")
    else:
        raise ValueError(service)
    subprocess.run(["docker", "image", "save", "-o", archive, image], check=True)
    check_layers(archive)


if __name__ == "__main__":
    main(*sys.argv[1:])
