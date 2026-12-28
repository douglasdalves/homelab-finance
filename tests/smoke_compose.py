"""Build an isolated local stack and check persistence through Nginx."""

import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
RECORDS = {
    "housing": {"year": 2026, "month": 1, "item": "test", "amount": 12},
    "investments": {
        "d": "2026-01-01",
        "c": "C",
        "a": "A",
        "t": "C",
        "q": 1,
        "p": 2,
        "b": "",
        "f": 0,
    },
    "fixed-income": {
        "d": "2026-01-01",
        "items": [
            {
                "b": "Test broker",
                "p": "CDB",
                "e": "Test issuer",
                "m": "2028-01-01",
                "r": "100% CDI",
                "c": "Renda Fixa",
                "q": 1,
                "price": 2,
                "net": 2,
                "gross": 2,
            }
        ],
    },
}


def request(base, route, record=None):
    body = None if record is None else json.dumps([record]).encode()
    req = Request(base + route, body, {"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return response.read()


def wait_ready(compose):
    address = compose("port", "finance-dashboard", "80")
    if not address.startswith("127.0.0.1:"):
        raise RuntimeError("Expected loopback port")
    base = "http://" + address
    for _ in range(30):
        try:
            request(base, "/api/housing")
            break
        except URLError:
            time.sleep(1)
    else:
        raise RuntimeError("API unavailable through Nginx")
    for path in (ROOT / "web").rglob("*"):
        if path.suffix in (".html", ".css"):
            route = "/" + path.relative_to(ROOT / "web").as_posix()
            if request(base, route) != path.read_bytes():
                raise RuntimeError("Unexpected content for " + route)
    return base


def main():
    project = "finance-test-" + uuid.uuid4().hex

    def compose(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", "infra/compose.yaml", *args],
            env={**os.environ, "FINANCE_PORT": "0"},
            cwd=ROOT,
            text=True,
        ).strip()

    compose("config", "--quiet")
    try:
        compose("up", "-d", "--build")
        before = compose("ps", "-q", "finance-api", "finance-dashboard").splitlines()
        base = wait_ready(compose)
        if compose("exec", "-T", "finance-api", "id", "-u") != "10001":
            raise RuntimeError("Unexpected API UID")
        for service, folder in (
            ("finance-api", "/app"),
            ("finance-dashboard", "/usr/share/nginx/html"),
        ):
            files = compose("exec", "-T", service, "find", folder, "-type", "f")
            if any(
                x in files for x in ("finance.db", ".json", ".env", ".xlsx", ".zip")
            ):
                raise RuntimeError("Unexpected private file")
        for route, record in RECORDS.items():
            request(base, "/api/" + route, record)
        compose("up", "-d", "--force-recreate")
        after = compose("ps", "-q", "finance-api", "finance-dashboard").splitlines()
        if len(before) != 2 or len(after) != 2 or set(before).intersection(after):
            raise RuntimeError("Containers were not recreated")
        base = wait_ready(compose)
        for route, record in RECORDS.items():
            if json.loads(request(base, "/api/" + route))["data"] != [record]:
                raise RuntimeError("Persistence failed for " + route)
        print("PASS: dashboard, API UID, file inspection and all three datasets")
    finally:
        compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    main()
