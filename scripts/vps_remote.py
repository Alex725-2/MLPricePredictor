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
import time
import uuid

ROOT = Path.home() / "mlpricepredictor-vps"
STATE = ROOT / "state.json"
LOCK = "deploy/compose.digests.json"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*cmd, cwd=None, capture=False, deadline=None):
    print("+", *cmd)
    timeout = None if deadline is None else deadline - time.monotonic()
    require(timeout is None or timeout > 0, "Истекло время проверки допуска")
    result = subprocess.run(cmd, cwd=cwd, check=True, text=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if capture else None, timeout=timeout)
    if capture:
        return result.stdout.strip()


PROFILE = "deploy/compose.fornex.json"
MIB = 1024 ** 2
LIMITS = {"ml": (768, 0.75), "backend": (192, 0.25), "frontend": (64, 0.10)}
PORT = 18081


PROFILES = {"fornex": LIMITS, "fornex-compact": {**LIMITS, "ml": (512, 0.75)}}
RESERVE = 512
SWAP_MIN = 1024


def limits_for(profile):
    require(isinstance(profile, str) and profile in PROFILES, "Неизвестный профиль Fornex")
    return PROFILES[profile]


def profile_path(profile):
    limits_for(profile)
    return f"deploy/compose.{profile}.json"


def budget_for(profile):
    return sum(memory for memory, _ in limits_for(profile).values())


def threshold(profile, swap_free):
    return budget_for(profile) + (RESERVE if swap_free >= SWAP_MIN else 2 * RESERVE)


def release_manifest(release):
    data = json.loads((release / "manifest.json").read_bytes())
    # Старые релизы хранили только таблицу файлов с исходным профилем.
    if "profile" not in data and "files" not in data and PROFILE in data:
        data = {"profile": "fornex", "files": data}
    require(set(data) == {"profile", "files"}, "Неверный манифест релиза")
    path = profile_path(data["profile"])
    files = data["files"]
    require(isinstance(files, dict) and LOCK in files and
            {profile_path(p) for p in PROFILES}.intersection(files) == {path},
            "Профиль не соответствует манифесту")
    return data


def release_profile(release):
    return release_manifest(release)["profile"]


def validate_override(profile, selected="fornex"):
    require(isinstance(profile, dict) and set(profile) == {"services"}, "Лишние разделы профиля Fornex")
    services = profile["services"]
    validate_profile(services, selected)
    for name, svc in services.items():
        allowed = {"cpus", "mem_limit", "memswap_limit"}
        keys = {"ml": {"ML_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"},
                "backend": {"History__Capacity"}, "frontend": set()}[name]
        if keys:
            allowed.add("environment")
        require(set(svc) == allowed and set(svc.get("environment", {})) == keys,
                f"Недопустимые параметры профиля {name}")


def validate_profile(services, selected="fornex"):
    require(isinstance(services, dict) and set(services) == set(LIMITS), "Неверный состав профиля Fornex")
    for name, (memory, cpu) in limits_for(selected).items():
        svc = services[name]
        require(isinstance(svc, dict) and str(svc.get("mem_limit")) == str(memory * MIB)
                and str(svc.get("memswap_limit")) == str(memory * MIB)
                and str(svc.get("cpus")) == str(cpu), f"Неверные ограничения {name}")
    env = services["ml"]["environment"]
    require(all(env.get(k) == "1" for k in ("ML_THREADS", "OPENBLAS_NUM_THREADS",
                                           "OMP_NUM_THREADS", "MKL_NUM_THREADS")), "Потоки ML")
    require(services["backend"]["environment"]["History__Capacity"] == "200", "Размер истории")


def metrics(stage):
    fields = {
        "meminfo": ("MemAvailable", "MemFree", "Cached", "AnonPages", "Dirty", "Writeback", "SwapFree"),
        "self/status": ("VmRSS", "VmHWM", "RssAnon"),
        "vmstat": ("pswpin", "pswpout", "oom_kill"),
    }
    values = []
    for source, keys in fields.items():
        try:
            rows = Path("/proc", source).read_text().splitlines()
            data = {parts[0].rstrip(":"): parts[1] for row in rows if len(parts := row.split()) >= 2}
            for key in keys:
                if key in data:
                    value = int(data[key])
                    values.append(f"{key}={value}" if source == "vmstat" else f"{key}={value / 1024:.2f}МиБ")
        except (OSError, ValueError):
            values.append(f"{source} недоступно")
    try:
        values.append("PSI " + " | ".join(Path("/proc/pressure/memory").read_text().splitlines()))
    except OSError:
        values.append("PSI недоступно")
    print(f"[{stage}]", *values)


def host_memory():
    values = {k.rstrip(":"): int(v) // 1024 for k, v, *_ in
              (line.split() for line in Path("/proc/meminfo").read_text().splitlines())}
    available, total, free = (values[k] for k in ("MemAvailable", "SwapTotal", "SwapFree"))
    print(f"MemAvailable={available} МиБ, Swap занято={total-free}/{total} МиБ, свободно={free} МиБ")
    return available, free


def cgroup(pid):
    line = next(s for s in Path(f"/proc/{pid}/cgroup").read_text().splitlines() if s.startswith("0::/"))
    path = Path("/sys/fs/cgroup") / line[4:]
    require(path != Path("/sys/fs/cgroup"), "Не определена cgroup контейнера")
    return path


def containers(release, *, deadline=None):
    ids = dc(release, "ps", "-a", "-q", capture=True, deadline=deadline).split()
    if not ids:
        return {}
    result = {}
    for item in json.loads(run("docker", "inspect", *ids, capture=True, deadline=deadline)):
        labels = item["Config"]["Labels"]
        name = labels["com.docker.compose.service"]
        require(labels["com.docker.compose.project"] == os.environ["COMPOSE_PROJECT_NAME"]
                and name in LIMITS and name not in result, "Неожиданный контейнер")
        result[name] = item
    return result


class MemoryShortage(RuntimeError):
    """Только нехватка памяти допускает повторный замер."""


def enforce(available, swap_free, credit, disk, minimum, port_ok, profile="fornex"):
    budget = available + credit
    errors = []
    needed = threshold(profile, swap_free)
    if available < RESERVE or budget < needed:
        errors.append(f"{profile}, Swap свободно {swap_free} МиБ, RAM {available} + {credit} МиБ "
                      f"своего стека, нужно {needed} и минимум {RESERVE} свободно")
    if disk < minimum:
        errors.append(f"диск {disk:.2f} ГиБ, нужно {minimum} ГиБ")
    if not port_ok:
        errors.append(f"порт {PORT} занят посторонним слушателем")
    if errors:
        error = RuntimeError if disk < minimum or not port_ok else MemoryShortage
        raise error("Запуск заблокирован. " + ". ".join(errors))


def admission(release=None, before_pull=False, profile="fornex", *, stabilize=False):
    stage = "подготовка" if release is None else ("pull" if before_pull else "запуск")
    metrics(f"Допуск: {stage}")
    if not stabilize:
        return check_resources(release, before_pull, profile)

    deadline = time.monotonic() + 30
    consecutive = 0
    while True:
        try:
            check_resources(release, before_pull, profile, deadline=deadline)
        except MemoryShortage as error:
            print(error)
            consecutive = 0
        else:
            consecutive += 1
        print(f"[{stage}] Последовательных успешных замеров: {consecutive}/3")
        remaining = deadline - time.monotonic()
        if consecutive == 3 and remaining >= 0:
            return
        if remaining < 2:
            break
        time.sleep(2)
        if time.monotonic() > deadline:
            break
    raise MemoryShortage(f"[{stage}] RAM не стабилизировалась в пределах 30 секунд")


def check_resources(release, before_pull, profile, *, deadline=None):
    if release is not None:
        profile = release_profile(release)
    limits = limits_for(profile)
    require("memory" in Path("/sys/fs/cgroup/cgroup.controllers").read_text().split(), "Нужна cgroup v2 с учётом памяти")
    storage = Path(run("docker", "info", "--format", "{{.DockerRootDir}}", capture=True, deadline=deadline))
    paths = [ROOT if ROOT.exists() else ROOT.parent, storage]
    if Path("/var/lib/containerd").exists():
        paths.append(Path("/var/lib/containerd"))
    disk = min(shutil.disk_usage(p).free for p in paths) / 2**30
    credit = 0
    own = False
    existing = containers(release, deadline=deadline) if release is not None else {}
    for name, item in existing.items():
        if not item["State"]["Running"]:
            continue
        group = cgroup(item["State"]["Pid"])
        stat = dict(row.split() for row in (group / "memory.stat").read_text().splitlines())
        credit += min(int(stat["anon"]) // MIB, limits[name][0])
        if name == "frontend":
            own = item["NetworkSettings"]["Ports"].get("8080/tcp") == [
                {"HostIp": "127.0.0.1", "HostPort": str(PORT)}]
    listeners = run("ss", "-Hltn", f"sport = :{PORT}", capture=True, deadline=deadline).splitlines()
    port_ok = not listeners or (own and len(listeners) == 1 and listeners[0].split()[3] == f"127.0.0.1:{PORT}")
    print(f"Диск {disk:.2f} ГиБ, свой anon {credit} МиБ, порт {PORT} допустим={port_ok}")
    enforce(*host_memory(), credit, disk, 10 if before_pull else 5, port_ok, profile)


def check_cgroup(group, mem, cpu):
    quota, period = (group / "cpu.max").read_text().split()
    require(int((group / "memory.max").read_text()) == mem * MIB
            and int((group / "memory.swap.max").read_text()) == 0
            and int(period) > 0 and int(quota) == cpu * int(period),
            f"Неверные ограничения cgroup {group.name}")


def report(release):
    expected = limits_for(release_profile(release))
    available, _ = host_memory()
    items = containers(release)
    errors = []
    for name, item in items.items():
        state, limits = item["State"], item["HostConfig"]
        health = state.get("Health", {}).get("Status")
        print(name, "Healthcheck", health, "OOMKilled", state["OOMKilled"], "RestartCount", item["RestartCount"])
        if state["OOMKilled"] or item["RestartCount"] or health != "healthy" or not state["Running"]:
            errors.append(name)
        if state["Running"]:
            group = cgroup(state["Pid"])
            peak = int((group / "memory.peak").read_text())
            events = dict(row.split() for row in (group / "memory.events").read_text().splitlines())
            print(name, f"memory.peak={peak/MIB:.2f} МиБ", events)
            mem, cpu = expected[name]
            check_cgroup(group, mem, cpu)
            if (int(events["oom_kill"]) or int(events["oom"]) or limits["Memory"] != mem * MIB
                    or limits["MemorySwap"] != mem * MIB or limits["NanoCpus"] != round(cpu * 1e9)):
                errors.append(name)
    if items:
        run("docker", "stats", "--no-stream", "--format",
            "{{.Name}} CPU {{.CPUPerc}} RAM {{.MemUsage}}", *(i["Id"] for i in items.values()))
    require(set(items) == set(LIMITS) and not errors and available >= RESERVE,
            f"Проверка ресурсов не пройдена. Сервисы {errors}, MemAvailable={available} МиБ")


def diagnose(port, profile):
    for cmd in ("cat /etc/os-release", "uname -m", "lscpu", "uptime", "free -h",
                "swapon --show", "df -hT", "docker version", "docker compose version",
                "docker ps --format {{.Names}}|{{.Image}}|{{.Status}}|{{.Ports}}", "docker network ls", "docker stats --no-stream",
                "ss -lntu", "systemctl is-active caddy", "caddy version"):
        try:
            run(*cmd.split())
        except (OSError, subprocess.CalledProcessError) as error:
            print("Недоступно или неактивно:", error)
    print("Python", platform.python_version(), "Каталог", ROOT)
    memory, swap = host_memory()
    needed = threshold(profile, swap)
    print(f"{profile}, лимиты {budget_for(profile)} МиБ, требуется {needed} МиБ RAM")
    checks = {"amd64": platform.machine() == "x86_64", "Python >=3.10": sys.version_info >= (3, 10),
              "CPU >=2": len(os.sched_getaffinity(0)) >= 2, f"RAM >={needed} МиБ": memory >= needed,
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


def stream_digest(source, size, destination=None):
    require(type(size) is int and size >= 0, "Неверный размер файла")
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        block = source.read(min(MIB, remaining))
        require(block, "Передача прервана")
        if destination is not None:
            require(destination.write(block) == len(block), "Неполная запись")
        digest.update(block)
        remaining -= len(block)
        del block
    return digest.hexdigest()


def matches(path, size, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as source:
        return stream_digest(source, size) == digest and not source.read(1)


def receive_file(source, target, size, digest):
    temp = target.with_name(uuid.uuid4().hex + ".part")
    output = temp.open("xb")
    try:
        with output:
            actual = stream_digest(source, size, output)
        require(actual == digest, f"Неверная SHA-256: {target.name}")
        require(not target.is_symlink() and not target.exists(), "Занятый путь файла")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def same_release(current, request):
    if not current or current[:40] != request["revision"]:
        return False
    saved = release_manifest(ROOT / current)
    saved["files"].pop("deploy/.env", None)
    return saved["profile"] == request["profile"] and saved["files"] == request["files"]


def receive(request):
    release = ROOT / (request["revision"] + "-" + uuid.uuid4().hex)
    release.mkdir()
    metrics("Начало подготовки релиза")
    print("Релиз", release)
    cache = ROOT / "objects"
    require(not cache.is_symlink(), "Ссылка вместо кэша")
    cache.mkdir(exist_ok=True)
    for name, (size, digest) in request["files"].items():
        target = release / name
        require(target.parent in [release / d for d in ("deploy", "scripts", "docs", "models")]
                and ".." not in Path(name).parts, name)
        target.parent.mkdir(exist_ok=True)
        model = name.startswith("models/")
        require(re.fullmatch("[0-9a-f]{64}", digest), "Неверный формат SHA-256")
        if model:
            metrics(f"До проверки {name}")
        obj = cache / digest
        if model and matches(obj, size, digest):
            print("Повторное использование", name)
            os.link(obj, target)
        else:
            print(request["nonce"] + " SEND " + name, flush=True)
            receive_file(sys.stdin.buffer, target, size, digest)
            if model:
                target.chmod(0o444)
                require(matches(target, size, digest), name)
                temp = cache / uuid.uuid4().hex
                os.link(target, temp)
                try:
                    temp.replace(obj)
                finally:
                    temp.unlink(missing_ok=True)
        require(matches(target, size, digest), name)
        print("SHA-256 OK", name, digest)
        if model:
            metrics(f"После проверки {name}")
    (release / "models").chmod(0o555)
    env = (release / "deploy/.env.example").read_text()
    env = re.sub(r"(?m)^FRONTEND_PORT=.*$", f"FRONTEND_PORT={request['port']}", env)
    env = re.sub(r"(?m)^MODEL_DIR=.*$", f"MODEL_DIR={release.as_posix()}/models", env)
    env = re.sub(r"(?m)^ML_THREADS=.*$", "ML_THREADS=1", env)
    env = re.sub(r"(?m)^HISTORY_CAPACITY=.*$", "HISTORY_CAPACITY=200", env)
    (release / "deploy/.env").write_text(env + "\nIMAGE_SHA=" + request["revision"] + "\n")
    env_bytes = (release / "deploy/.env").read_bytes()
    request["files"]["deploy/.env"] = [len(env_bytes), hashlib.sha256(env_bytes).hexdigest()]
    manifest = {"profile": request["profile"], "files": request["files"]}
    (release / "manifest.json").write_text(json.dumps(manifest))
    metrics("Релиз подготовлен")
    return release.name


def dc(release, *args, capture=False, deadline=None):
    return run("docker", "compose", "--env-file", "deploy/.env", "-f", "deploy/compose.ghcr.yaml",
               "-f", profile_path(release_profile(release)), "-f", LOCK, *args, cwd=release, capture=capture, deadline=deadline)


def preflight(release, pull=False):
    manifest = release_manifest(release)
    profile = manifest["profile"]
    print("Проверка релиза", release.name, profile, budget_for(profile), "МиБ")
    for name, spec in manifest["files"].items():
        require(matches(release / name, *spec), name)
        if name.startswith("models/"):
            metrics(f"Повторная проверка {name}")
    metrics("До проверки Compose")
    validate_override(json.loads((release / profile_path(profile)).read_bytes()), profile)
    dc(release, "config", "--quiet")
    config = json.loads(dc(release, "config", "--format", "json", capture=True))
    images = json.loads((release / LOCK).read_text())["services"]
    require(config["name"] == os.environ["COMPOSE_PROJECT_NAME"] and
            set(config["services"]) == set(images), "Неверный проект")
    services = config["services"]
    validate_profile(services, profile)
    port, = services["frontend"]["ports"]
    require(port["host_ip"] == "127.0.0.1" and int(port["published"]) == PORT and port["target"] == 8080
            and not services["ml"].get("ports") and not services["backend"].get("ports"), "Публикация портов")
    metrics("Compose проверен")
    if pull:
        admission(release, before_pull=True, stabilize=True)
        dc(release, "pull")
        metrics("После pull")
    for service, entry in images.items():
        image = entry["image"]
        require(config["services"][service]["image"] == image, image)
        revision = run("docker", "image", "inspect", "--format",
                       '{{index .Config.Labels "org.opencontainers.image.revision"}}', image, capture=True)
        require(revision == release.name[:40], image)


def start(release):
    try:
        print("[Запуск контейнеров]")
        dc(release, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "300")
        report(release)
        metrics("До функциональной проверки")
        run("python3", "-IB", "scripts/verify_linux.py", "--revision", release.name[:40],
            "--profile", profile_path(release_profile(release)), "--digests", LOCK, cwd=release)
    except BaseException:
        try:
            report(release)
        except Exception as error:
            print("Диагностика сбоя", error)
        raise
    report(release)
    metrics("После функциональной проверки")


def switch(state, candidate, *, deploy=False):
    if deploy:
        admission(ROOT / candidate, stabilize=True)
    else:
        admission(ROOT / candidate)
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
            preflight(ROOT / old)
            admission(ROOT / old)
            start(ROOT / old)
        else:
            dc(ROOT / candidate, "stop")
        save(dict(state, pending=None, failed=candidate))
        raise


def manage(request):
    import fcntl
    action = request["action"]
    selected = profile_path(request["profile"])
    if action == "deploy":
        overrides = {profile_path(p) for p in PROFILES}.intersection(request["files"])
        require(overrides == {selected}, "Неверный комплект профиля")
    require(request["port"] == PORT, "Для Fornex нужен порт 18081")
    require(sys.version_info >= (3, 10) and platform.machine() == "x86_64", "Нужен Linux amd64, Python 3.10+")
    require(re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(ROOT)), "Путь HOME")
    os.umask(0o077)
    new = not ROOT.exists()
    if new:
        require(action == "deploy", "Нет установки")
        admission(before_pull=True, profile=request["profile"], stabilize=True)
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
        require(state["port"] == PORT, "Порт сохранённого проекта отличается")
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
                admission(ROOT / current)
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
            elif not new:
                admission(before_pull=True, profile=request["profile"], stabilize=True)
            if same_release(current, request):
                candidate = current
            else:
                candidate = receive(request)
            preflight(ROOT / candidate, pull=True)
        switch(state, candidate, deploy=action == "deploy")


def main():
    os.environ.pop("DOCKER_CONTEXT", None)
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    request = json.loads(sys.stdin.buffer.readline())
    if request["action"] == "diagnose":
        diagnose(request["port"], request["profile"])
    else:
        manage(request)
    print(request["nonce"] + " DONE")


if __name__ == "__main__":
    main()
