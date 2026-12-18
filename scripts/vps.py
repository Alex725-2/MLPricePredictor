"""Подготовка проверенного набора файлов и обмен с VPS через OpenSSH."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
import uuid
import zlib
from base64 import b64encode

if __package__:
    from . import vps_remote as policy
else:
    import vps_remote as policy

SERVICES = ("ml", "backend", "frontend")
NAMES = {"car_price_model.cbm", "catboost_metadata.json", "dummy_regressor.joblib",
         "linear_regression.joblib", "random_forest.joblib"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


@dataclass(frozen=True)
class Model:
    path: Path
    size: int
    digest: str


def file_spec(data):
    if isinstance(data, Model):
        return [data.size, data.digest]
    return [len(data), hashlib.sha256(data).hexdigest()]


def send_file(data, output):
    if isinstance(data, Model):
        path = data.path
        require(path.resolve() == Path.cwd() / path and not path.is_symlink(), "Изменился путь модели")
        with path.open("rb") as source:
            digest = policy.stream_digest(source, data.size, output)
            require(digest == data.digest and not source.read(1), f"Модель изменилась: {path}")
    else:
        output.write(data)
    output.flush()


def prepare(args):
    sha = args.revision
    require(re.fullmatch("[a-f0-9]{40}", sha), "Нужен полный SHA")
    lines = Path(args.digests).read_text(encoding="utf-8-sig").splitlines()
    require(len(lines) == 3, "Нужен digests.txt из publish")
    services = {}
    for name in SERVICES:
        repo = "ghcr.io/alex725-2/mlpricepredictor-" + name
        prefix = repo + ":" + sha + " "
        line, = [s for s in lines if s.startswith(prefix)]
        digest = line[len(prefix):]
        require(re.fullmatch("sha256:[a-f0-9]{64}", digest), line)
        services[name] = {"image": repo + "@" + digest}
    lock = {"services": services}
    if args.action == "deploy" or Path(args.digests).name == "digests.txt":
        artifact = Path(args.digests).with_name("compose.digests.json")
        require(Path(args.digests).name == "digests.txt" and
                json.loads(artifact.read_bytes()) == lock, "Нужны оба файла одного артефакта publish")
    files = {path: subprocess.check_output(["git", "show", sha + ":" + path])
             for path in ("deploy/models.json", "deploy/compose.ghcr.yaml",
                          "docs/model_comparison_report.json", "deploy/.env.example")}
    profile = policy.profile_path(args.profile)
    files[profile] = Path(profile).read_bytes()
    policy.validate_override(json.loads(files[profile]), args.profile)
    files["scripts/verify_linux.py"] = Path("scripts/verify_linux.py").read_bytes()
    files["deploy/compose.digests.json"] = json.dumps(lock).encode()
    models = json.loads(files["deploy/models.json"])["files"]
    require(len(models) == 5 and {m["name"] for m in models} == NAMES, "Состав моделей")
    for item in models:
        path = Path("models") / item["name"]
        require(item["path"] == path.as_posix() and path.resolve() == Path.cwd() / path,
                "Недопустимый путь модели")
        model = Model(path, item["bytes"], item["sha256"])
        require(policy.matches(path, model.size, model.digest), f"Неверная модель {path}")
        files[item["path"]] = model
    return files


def remote(args, files):
    require(re.fullmatch(r"[a-zA-Z_][\w.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.target),
            "Нужен Target user@host")
    cmd = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
           "-oForwardAgent=no", "-oClearAllForwardings=yes", "-oConnectTimeout=15",
           "-oServerAliveInterval=20", "-oServerAliveCountMax=3", "-p", str(args.port)]
    if args.identity:
        cmd += ["-oIdentitiesOnly=yes", "-i", args.identity]
    code = b64encode(zlib.compress(Path("scripts/vps_remote.py").read_bytes())).decode()
    cmd += [args.target, f"""python3 -IBu -c 'import base64,zlib;exec(zlib.decompress(base64.b64decode("{code}")))'"""]
    nonce = uuid.uuid4().hex
    header = dict(profile=args.profile, nonce=nonce, action=args.action, revision=args.revision, port=args.frontend,
                  files={k: file_spec(v) for k, v in files.items()})
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc:
        proc.stdin.write(json.dumps(header).encode() + b"\n")
        proc.stdin.flush()
        done = False
        for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            logging.info("%s", line)
            if line == nonce + " DONE":
                done = True
            if line.startswith(nonce + " SEND "):
                key = line.split(" ", 2)[2]
                send_file(files.pop(key), proc.stdin)
        require(proc.wait() == 0 and done, f"SSH завершился с кодом {proc.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices="check diagnose deploy rollback status logs stop".split())
    parser.add_argument("--target", default="")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--profile", choices=tuple(policy.PROFILES), default="fornex")
    parser.add_argument("--frontend", type=int, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--digests", required=True)
    parser.add_argument("--identity")
    args = parser.parse_args()
    folder = Path(".tmp/vps")
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / f"{args.action}-{uuid.uuid4().hex}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(log, encoding="utf8"), logging.StreamHandler(sys.stdout)])
    try:
        logging.info("%s %s %s", log, args.action, args.target)
        require(sys.version_info[:3] == (3, 12, 10), "Нужен Python 3.12.10")
        logging.info("Запрошен профиль %s, %d МиБ, TCP %s", args.profile, policy.budget_for(args.profile), args.frontend)
        if args.action in ("deploy", "check"):
            require(args.frontend == 18081, "Для Fornex требуется порт 18081")
        files = prepare(args) if args.action in ("deploy", "check") else {}
        for key, data in files.items():
            logging.info("%s %d %s", key, *file_spec(data))
        if files:
            logging.info("%s %s", args.revision, files["deploy/compose.digests.json"].decode())
        if args.action != "check":
            remote(args, files)
        logging.info("OK")
    except Exception:
        logging.exception("Ошибка")
        sys.exit(1)


if __name__ == "__main__":
    main()
