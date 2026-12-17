"""Блокируем любой CRITICAL и HIGH с опубликованным исправлением."""
import json
import sys
from pathlib import Path


def main(path):
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    results = report["Results"]
    if not any(r.get("Class") == "os-pkgs" for r in results):
        raise ValueError("Trivy не проверил системные пакеты")
    blocked = 0
    for result in results:
        for v in result.get("Vulnerabilities", []):
            severity = v["Severity"]
            if severity not in ("CRITICAL", "HIGH"):
                continue
            fixed = v.get("FixedVersion", "").strip()
            print(severity, v["VulnerabilityID"], v["PkgName"], v["InstalledVersion"],
                  "→", fixed or "исправления нет")
            blocked += int(severity == "CRITICAL" or bool(fixed))
    if blocked:
        sys.exit(f"Публикация заблокирована. Число блокирующих находок: {blocked}")


if __name__ == "__main__":
    main(sys.argv[1])
