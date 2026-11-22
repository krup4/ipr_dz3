import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
N = 10
WAIT = ["--wait", "--wait-timeout", "30"]


def request(url, path, expected_status=200, method="GET"):
    try:
        response = urlopen(Request(url + path, method=method), timeout=8)
    except HTTPError as error:
        response = error

    with response:
        body = json.load(response)
        if response.status != expected_status:
            raise RuntimeError(f"{method} {path}: expected: {expected_status}, got: {response.status}")
        return body


def check_count(body, expected):
    if body["count"] != expected or body["storage"] != "redis":
        raise RuntimeError(f"expected: {expected}, got: {body}")


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, interrupt)
    project = "redis-check-" + uuid4().hex[:12]
    env = dict(os.environ, APP_ENV_FILE=".env.example", HOST_PORT="0")
    command = ["docker", "compose", "-f", "docker-compose.yaml", "-p", project]

    def compose(*args, stdout=None):
        return subprocess.run(
            command + list(args), cwd=ROOT, env=env, stdout=stdout,
            check=True, timeout=180,
        ).stdout

    def app_url():
        address = compose("port", "app", "8000", stdout=subprocess.PIPE).decode()
        port = address.splitlines()[0].rsplit(":", 1)[1]
        return "http://127.0.0.1:" + port

    stage = "run test project"
    try:
        print(f"Проект: {project}", flush=True)
        compose("up", *WAIT)
        url = app_url()

        stage = "check count"
        check_count(request(url, "/"), 0)
        for count in range(1, N + 1):
            check_count(request(url, "/increment", method="POST"), count)
        print(f"count: {N}", flush=True)

        stage = "restart project"
        compose("up", "--no-deps", "--force-recreate", *WAIT, "app")
        url = app_url()
        check_count(request(url, "/"), N)
        app_id = compose("ps", "-q", "app", stdout=subprocess.PIPE)
        print(f"after restart app count: {N}", flush=True)

        stage = "stop redis"
        compose("stop", "redis")
        request(url, "/healthz", 200)
        request(url, "/readyz", 503)
        request(url, "/increment", 503, method="POST")
        print("without redis: healthz=200, readyz=503, POST increment=503", flush=True)

        stage = "start redis"
        compose("start", *WAIT, "redis")
        if compose("ps", "-q", "app", stdout=subprocess.PIPE) != app_id:
            raise RuntimeError("container app was changed")
        check_count(request(url, "/"), N)
        check_count(request(url, "/increment", method="POST"), N + 1)
        print(f"after restart redis: GET {N}, POST {N + 1}", flush=True)

        stage = "backup"
        compose("stop", "app", "redis")
        backup = ROOT / "backups" / (project + ".tar.gz")
        backup.parent.mkdir(exist_ok=True)
        archive = compose("run", "--rm", "-T", "redis",
                          "tar", "-czf", "-", "-C", "/data", ".", stdout=subprocess.PIPE)
        backup.write_bytes(archive)
        print(f"backup was saved: backups/{backup.name}", flush=True)

    except (Exception, KeyboardInterrupt) as error:
        sys.exit(f"stage: {stage}: {error or 'проверка прервана'}")
    finally:
        try:
            compose("down", "-v")
        except (Exception, KeyboardInterrupt) as error:
            sys.exit(f"error in cleaning {project}: {error or 'проверка прервана'}")

    print("success")


if __name__ == "__main__":
    main()
