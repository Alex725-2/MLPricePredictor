"""Выполняется через SSH на Linux. Диагностика не создаёт каталоги."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import uuid

ROOT = Path.home() / "mlpricepredictor-vps"
STATE = ROOT / "state.json"
LOCK = "deploy/compose.digests.json"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*cmd, cwd=None, capture=False):
    print("+", *cmd)
    result = subprocess.run(cmd, cwd=cwd, check=True, text=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.strip()


def diagnose(port):
    for cmd in ("cat /etc/os-release", "uname -m", "lscpu", "uptime", "free -h",
                "swapon --show", "df -hT", "docker version", "docker compose version",
                "docker ps --format {{.Names}}|{{.Image}}|{{.Status}}|{{.Ports}}", "docker network ls", "docker stats --no-stream",
                "ss -lntu", "systemctl is-active caddy", "caddy version"):
        try:
            run(*cmd.split())
        except (OSError, subprocess.CalledProcessError) as error:
            print("Недоступно или неактивно:", error)
    print("Python", platform.python_version(), "Каталог", ROOT)
    memory = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1])
    checks = {"amd64": platform.machine() == "x86_64", "Python >=3.10": sys.version_info >= (3, 10),
              "CPU >=2": len(os.sched_getaffinity(0)) >= 2, "RAM доступно >=4 GiB": memory >= 4194304,
              "диск HOME >=10 GiB": shutil.disk_usage(Path.home()).free >= 10 * 2**30}
    try:
        storage = run("docker", "info", "--format", "{{.DockerRootDir}}", capture=True)
        print("DockerRootDir", storage)
        checks["диск Docker >=10 GiB"] = shutil.disk_usage(storage).free >= 10 * 2**30
    except (OSError, subprocess.CalledProcessError):
        checks["диск Docker >=10 GiB"] = None
    try:
        checks[f"TCP {port} свободен по ss"] = not run("ss", "-Hltn", f"sport = :{port}", capture=True)
    except (OSError, subprocess.CalledProcessError):
        checks["порт"] = None
    for label, ok in checks.items():
        print(label, {True: "OK", False: "ВНИМАНИЕ", None: "НЕИЗВЕСТНО"}[ok])
    print("Ориентиры выполнены" if all(checks.values()) else "Требуется разбор до запуска")


def save(state):
    temp = ROOT / "state.tmp"
    temp.write_text(json.dumps(state))
    temp.replace(STATE)


def matches(path, size, digest):
    return (not path.is_symlink() and path.is_file() and path.stat().st_size == size
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest)


def receive(request):
    release = ROOT / (request["revision"] + "-" + uuid.uuid4().hex)
    release.mkdir()
    print("Релиз", release)
    cache = ROOT / "objects"
    cache.mkdir(exist_ok=True)
    for name, (size, digest) in request["files"].items():
        target = release / name
        require(target.parent in [release / d for d in ("deploy", "scripts", "docs", "models")]
                and ".." not in Path(name).parts, name)
        target.parent.mkdir(exist_ok=True)
        model = name.startswith("models/")
        obj = cache / digest
        if model and matches(obj, size, digest):
            print("Повторное использование", name)
            os.link(obj, target)
        else:
            print(request["nonce"] + " SEND " + name, flush=True)
            data = sys.stdin.buffer.read(size)
            require(len(data) == size, "Передача прервана")
            target.write_bytes(data)
            if model:
                target.chmod(0o444)
                require(matches(target, size, digest), name)
                temp = cache / uuid.uuid4().hex
                os.link(target, temp)
                temp.replace(obj)
        require(matches(target, size, digest), name)
        print("SHA-256 OK", name, digest)
    (release / "models").chmod(0o555)
    env = (release / "deploy/.env.example").read_text()
    env = re.sub(r"(?m)^FRONTEND_PORT=.*$", f"FRONTEND_PORT={request['port']}", env)
    env = re.sub(r"(?m)^MODEL_DIR=.*$", f"MODEL_DIR={release.as_posix()}/models", env)
    (release / "deploy/.env").write_text(env + "\nIMAGE_SHA=" + request["revision"] + "\n")
    env_bytes = (release / "deploy/.env").read_bytes()
    request["files"]["deploy/.env"] = [len(env_bytes), hashlib.sha256(env_bytes).hexdigest()]
    (release / "manifest.json").write_text(json.dumps(request["files"]))
    return release.name


def dc(release, *args, capture=False):
    return run("docker", "compose", "--env-file", "deploy/.env", "-f", "deploy/compose.ghcr.yaml",
               "-f", LOCK, *args, cwd=release, capture=capture)


def preflight(release, pull=False):
    for name, spec in json.loads((release / "manifest.json").read_text()).items():
        require(matches(release / name, *spec), name)
    dc(release, "config", "--quiet")
    config = json.loads(dc(release, "config", "--format", "json", capture=True))
    images = json.loads((release / LOCK).read_text())["services"]
    require(config["name"] == os.environ["COMPOSE_PROJECT_NAME"] and
            set(config["services"]) == set(images), "Неверный проект")
    if pull:
        dc(release, "pull")
    for service, entry in images.items():
        image = entry["image"]
        require(config["services"][service]["image"] == image, image)
        revision = run("docker", "image", "inspect", "--format",
                       '{{index .Config.Labels "org.opencontainers.image.revision"}}', image, capture=True)
        require(revision == release.name[:40], image)


def start(release):
    dc(release, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "300")
    run("python3", "-IB", "scripts/verify_linux.py", "--revision", release.name[:40],
        "--digests", LOCK, cwd=release)


def switch(state, candidate):
    old = state.get("current")
    state["pending"] = candidate
    save(state)
    try:
        start(ROOT / candidate)
        previous = state.get("previous") if candidate == old else old
        save(dict(state, current=candidate, previous=previous, pending=None))
    except BaseException:
        print("Ошибка запуска или проверки. Восстановление", old)
        if old:
            start(ROOT / old)
        else:
            dc(ROOT / candidate, "stop")
        save(dict(state, pending=None, failed=candidate))
        raise


def manage(request):
    import fcntl
    action = request["action"]
    require(sys.version_info >= (3, 10) and platform.machine() == "x86_64", "Нужен Linux amd64, Python 3.10+")
    require(re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(ROOT)), "Путь HOME")
    os.umask(0o077)
    new = not ROOT.exists()
    if new:
        require(action == "deploy", "Нет установки")
        ROOT.mkdir()
    require(not ROOT.is_symlink() and ROOT.stat().st_uid == os.getuid()
            and ROOT.stat().st_mode & 0o077 == 0, "Нужен собственный закрытый каталог")
    require(new or STATE.is_file(), "Чужой каталог")
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if new:
            save({"project": "mlpricepredictor-" + uuid.uuid4().hex, "port": request["port"]})
        state = json.loads(STATE.read_text())
        print(state)
        require(re.fullmatch("mlpricepredictor-[0-9a-f]{32}", state["project"]), "Неверное имя")
        for key in list(os.environ):
            if key.startswith(("COMPOSE_", "DOCKER_")) or key in (
                    "IMAGE_SHA", "MODEL_DIR", "FRONTEND_PORT", "ML_THREADS", "SWAGGER_ENABLED",
                    "HISTORY_CAPACITY", "FASTAPI_TIMEOUT_SECONDS"):
                del os.environ[key]
        os.environ.update(COMPOSE_PROJECT_NAME=state["project"], DOCKER_HOST="unix:///var/run/docker.sock")
        current = state.get("current")
        pending = state.get("pending")
        if action in ("logs", "status", "stop"):
            selected = pending or current or state.get("failed")
            require(selected, "Нет релиза")
            args = {"logs": ["logs", "--tail", "100"], "status": ["ps", "-a"], "stop": ["stop"]}
            return dc(ROOT / selected, *args[action])
        if pending:
            require(action == "rollback", "Незавершённый запуск. Используйте Rollback")
            if current:
                preflight(ROOT / current)
                start(ROOT / current)
            else:
                dc(ROOT / pending, "stop")
            return save(dict(state, pending=None))
        if action == "rollback":
            candidate = state.get("previous")
            require(candidate, "Нет предыдущего релиза")
            preflight(ROOT / candidate)
        else:
            require(action == "deploy" and state["port"] == request["port"], "Проверьте порт")
            if current:
                preflight(ROOT / current)
            else:
                require(not run("ss", "-Hltn", f"sport = :{state['port']}", capture=True), "Порт занят")
            saved = json.loads((ROOT / current / "manifest.json").read_text()) if current else {}
            saved.pop("deploy/.env", None)
            if current and current[:40] == request["revision"] and saved == request["files"]:
                candidate = current
            else:
                candidate = receive(request)
            preflight(ROOT / candidate, pull=True)
        switch(state, candidate)


def main():
    os.environ.pop("DOCKER_CONTEXT", None)
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    request = json.loads(sys.stdin.buffer.readline())
    if request["action"] == "diagnose":
        diagnose(request["port"])
    else:
        manage(request)
    print(request["nonce"] + " DONE")


if __name__ == "__main__":
    main()
