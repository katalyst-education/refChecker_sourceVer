#!/usr/bin/env python3
"""Smoke-test a locally built SourceVerifier image (no credentials or live providers)."""

import argparse
import http.client
import json
import shutil
import subprocess
import sys
import time
import uuid
from html.parser import HTMLParser
from urllib.parse import urlsplit


class FrontendShell(HTMLParser):
    def __init__(self):
        super().__init__()
        self.has_root = False
        self.modules = []
        self.assets = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and attrs.get("id") == "root":
            self.has_root = True
        if tag == "script" and attrs.get("type") == "module" and attrs.get("src"):
            self.modules.append(attrs["src"])
            self.assets[attrs["src"]] = {"text/javascript", "application/javascript"}
        if tag == "link" and attrs.get("href"):
            media_types = {
                "modulepreload": {"text/javascript", "application/javascript"},
                "stylesheet": {"text/css"},
                "icon": {"image/svg+xml"},
            }.get(attrs.get("rel"))
            if media_types:
                self.assets[attrs["href"]] = media_types


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def http_get(port, path, media_types):
    request = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        request.request("GET", path)
        reply = request.getresponse()
        media_type = (reply.getheader("Content-Type") or "").split(";", 1)[0].strip()
        require(reply.status == 200 and media_type in media_types,
                f"GET {path}: expected HTTP 200 and {media_types}, got {reply.status} {media_type}")
        payload = reply.read()
        require(payload.strip(), f"GET {path}: empty response")
        return payload
    finally:
        request.close()


def check_http(port):
    shell = FrontendShell()
    shell.feed(http_get(port, "/help", {"text/html"}).decode())
    require(shell.has_root and shell.modules, "/help: missing React mount or module entrypoint")
    require(all(path.startswith("/assets/") and urlsplit(path).path.endswith(".js")
                for path in shell.modules), "/help: expected a production bundle under /assets/")
    for path, media_types in shell.assets.items():
        url = urlsplit(path)
        require(not url.scheme and not url.netloc and url.path.startswith("/"),
                f"/help: expected a same-origin asset, got {path}")
        payload = http_get(port, path, media_types)
        require(not payload.lstrip().lower().startswith((b"<!doctype html", b"<html")),
                f"GET {path}: received the HTML fallback instead of the asset")
    history = json.loads(http_get(port, "/api/history?limit=1", {"application/json"}))
    require(history == [], f"expected empty SQLite history for a fresh volume, got {history!r}")
    print(f"HTTP OK: /help, {len(shell.assets)} referenced assets, empty /api/history", flush=True)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=75).strip()


def wait_for_health(container):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        state, health = docker(
            "inspect", "--format", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}"
            "{{else}}missing{{end}}", container,
        ).split()
        require(state == "running" and health not in {"missing", "unhealthy"},
                f"container state: {state}, Docker HEALTHCHECK: {health}")
        if health == "healthy":
            return
        time.sleep(2)
    raise RuntimeError("timed out waiting for Docker HEALTHCHECK to report healthy")


# Execute as the image user (no docker exec --user). Check the server's real
# effective UID as well as that of the writer, to catch accidental root startup.
VOLUME_CHECK = r"""
import os
import sys
from pathlib import Path

status = Path('/proc/1/status').read_text().splitlines()
uid = next(int(line.split()[2]) for line in status if line.startswith('Uid:'))
if uid == 0 or uid != os.geteuid():
    raise SystemExit(f'Expected the server and writer to use the same non-root UID, got {uid}/{os.geteuid()}')
marker = Path('/app/data/.docker-smoke')
phase, token = sys.argv[1:]
if phase == 'create':
    with marker.open('x') as stream:
        stream.write(token)
else:
    if marker.read_text() != token:
        raise SystemExit('/app/data marker did not survive container recreation')
    with marker.open('a') as stream:
        stream.write('\nverified after recreation')
print(f'Volume {phase} OK (server and writer UID {uid})')
"""


def smoke(image):
    require(shutil.which("docker"), "Docker CLI is not available; no container smoke ran")
    architecture = docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image)
    require(architecture == "linux/amd64", f"expected a linux/amd64 image, got {architecture}")
    token = uuid.uuid4().hex
    volume = f"sourceverifier-smoke-{token}"
    docker("volume", "create", volume)
    container = None
    try:
        for phase in ("create", "recreate"):
            container = f"{volume}-{phase}"
            docker("run", "--detach", "--pull=never", "--name", container,
                   "--publish", "127.0.0.1::8000", "--cap-drop=ALL",
                   "--security-opt=no-new-privileges:true",
                   "--mount", f"type=volume,source={volume},target=/app/data", image)
            wait_for_health(container)
            print(f"Docker HEALTHCHECK: healthy ({phase})", flush=True)
            host, port = docker("port", container, "8000/tcp").rsplit(":", 1)
            require(host == "127.0.0.1", f"unexpected non-loopback port binding: {host}")
            check_http(int(port))
            print(docker("exec", container, "python", "-c", VOLUME_CHECK, phase, token), flush=True)
            docker("rm", "-f", container)
            container = None
    except Exception:
        if container:
            subprocess.run(["docker", "logs", "--tail", "100", container], timeout=15, check=False)
        raise
    finally:
        if container:
            subprocess.run(["docker", "rm", "-f", container], timeout=30, check=False)
        docker("volume", "rm", volume)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="local image tag or ID (linux/amd64)")
    args = parser.parse_args()
    try:
        smoke(args.image)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Docker smoke failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
