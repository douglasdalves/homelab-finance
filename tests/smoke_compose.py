"""Build an isolated local stack and check persistence through Nginx."""

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
EMULATED = os.environ.get("FINANCE_TEST_QEMU") == "1"
WAIT_SECONDS = "120" if EMULATED else "60"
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
    with urlopen(req, timeout=8) as response:
        return response.read()


def wait_ready(compose):
    address = compose("port", "finance-dashboard", "80")
    if not address.startswith("127.0.0.1:"):
        raise RuntimeError("Expected loopback port")
    base = "http://" + address
    for _ in range(30):
        try:
            if json.loads(request(base, "/api/health")) != {"ok": True}:
                raise RuntimeError("Unexpected health response")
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


def expect_error(base, route, statuses):
    try:
        request(base, route)
    except HTTPError as exc:
        if exc.code in statuses:
            return
        raise
    raise RuntimeError("Unexpected success for " + route)


def inspect_value(container, expression):
    return subprocess.check_output(
        ["docker", "inspect", "-f", expression, container], text=True
    ).strip()


def report_failure(compose):
    """Collect diagnostics while the isolated containers still exist."""
    for args in (("ps", "-a"), ("logs", "--no-color", "--tail", "60")):
        try:
            print(compose(*args), file=sys.stderr)
        except subprocess.CalledProcessError as exc:
            print(exc, file=sys.stderr)
    for service in ("finance-api", "finance-dashboard"):
        try:
            container = compose("ps", "-a", "-q", service)
            if container:
                state = inspect_value(container, "{{json .State.Health}}")
                print(f"{service} health: {state}", file=sys.stderr)
        except subprocess.CalledProcessError as exc:
            print(exc, file=sys.stderr)


def check_platform(compose):
    expected = os.environ.get("DOCKER_DEFAULT_PLATFORM")
    images = {}
    for service in ("finance-api", "finance-dashboard"):
        image = inspect_value(compose("ps", "-q", service), "{{.Image}}")
        actual = inspect_value(image, "{{.Os}}/{{.Architecture}}")
        if expected and actual != expected:
            raise RuntimeError(f"{service}: expected {expected}, got {actual}")
        label = '{{index .Config.Labels "org.opencontainers.image.revision"}}'
        if inspect_value(image, label) != os.environ.get("GITHUB_SHA", "local"):
            raise RuntimeError(f"Unexpected revision for {service}")
        images[service] = image
        print(f"PASS: {service} on {actual}")
    return images


def export_images(images):
    directory = os.environ.get("FINANCE_EXPORT_DIR")
    if not directory:
        return
    arch = os.environ["DOCKER_DEFAULT_PLATFORM"].split("/")[-1]
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    tags = []
    for service, component in (("finance-api", "api"), ("finance-dashboard", "web")):
        tag = f"finance-ci-{component}:{arch}"
        subprocess.run(["docker", "tag", images[service], tag], check=True)
        tags.append(tag)
    archive = destination / f"images-{arch}.tar"
    subprocess.run(["docker", "save", "-o", str(archive), *tags], check=True)


def check_recovery(compose, base):
    web = compose("ps", "-q", "finance-dashboard")
    ip = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
    health = "{{.State.Health.Status}}"
    old_ip = inspect_value(compose("ps", "-q", "finance-api"), ip)
    compose("rm", "-s", "-f", "finance-api")
    expect_error(base, "/api/health", {502, 504})
    request(base, "/dashboard.html")
    for _ in range(40):
        if inspect_value(web, health) == "unhealthy":
            break
        time.sleep(1)
    else:
        raise RuntimeError("Dashboard failed to detect API outage")

    # Occupy a network address so Docker does not immediately reuse the old IP.
    holder = compose(
        "run", "-d", "--no-deps", "--entrypoint", "sleep", "finance-dashboard", "90"
    )
    try:
        compose("up", "-d", "--wait", "--wait-timeout", WAIT_SECONDS, "finance-api")
    finally:
        subprocess.run(["docker", "rm", "-f", holder], check=True)
    new_ip = inspect_value(compose("ps", "-q", "finance-api"), ip)
    if not new_ip or old_ip == new_ip:
        raise RuntimeError("API address did not change")
    for _ in range(30):
        if inspect_value(web, health) == "healthy":
            break
        time.sleep(1)
    else:
        raise RuntimeError("Dashboard failed to recover")
    if compose("ps", "-q", "finance-dashboard") != web:
        raise RuntimeError("Dashboard was replaced")
    if wait_ready(compose) != base:
        raise RuntimeError("Dashboard address changed")
    print("PASS: proxy detected outage and recovered after API IP change")


def main():
    project = "finance-test-" + uuid.uuid4().hex
    compose_files = ["-f", "infra/compose.yaml"]
    if EMULATED:
        compose_files.extend(["-f", "infra/compose.qemu.yaml"])

    def compose(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, *compose_files, *args],
            env={**os.environ, "FINANCE_PORT": "0"},
            cwd=ROOT,
            text=True,
        ).strip()

    compose("config", "--quiet")
    try:
        compose("up", "-d", "--build", "--wait", "--wait-timeout", WAIT_SECONDS)
        images = check_platform(compose)
        before = compose("ps", "-q", "finance-api", "finance-dashboard").splitlines()
        base = wait_ready(compose)
        for path in (
            "/finance.db",
            "/data/finance.db",
            "/investments.json",
            "/fixed_income.json",
            "/.env",
            "/config/.env",
            "/server.py",
        ):
            expect_error(base, path, {403, 404})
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
        compose(
            "up", "-d", "--force-recreate", "--wait", "--wait-timeout", WAIT_SECONDS
        )
        after = compose("ps", "-q", "finance-api", "finance-dashboard").splitlines()
        if len(before) != 2 or len(after) != 2 or set(before).intersection(after):
            raise RuntimeError("Containers were not recreated")
        base = wait_ready(compose)
        check_recovery(compose, base)
        for route, record in RECORDS.items():
            if json.loads(request(base, "/api/" + route))["data"] != [record]:
                raise RuntimeError("Persistence failed for " + route)
        if check_platform(compose) != images:
            raise RuntimeError("Images changed during the integration test")
        export_images(images)
        print("PASS: dashboard, API UID, file inspection and all three datasets")
    except Exception:
        report_failure(compose)
        raise
    finally:
        compose("down", "--volumes", "--rmi", "local", "--remove-orphans")


if __name__ == "__main__":
    main()
