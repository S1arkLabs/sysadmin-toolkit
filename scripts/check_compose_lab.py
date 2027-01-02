"""Disposable HTTPS/PostgreSQL deployment smoke. Only synthetic records and test-owned volumes."""
import argparse
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_inventory_lab import initialize


def smoke(work, port):
    host = "inventory.test"
    password = secrets.token_urlsafe(24)
    for name in ("pyproject.toml", "README.md", "LICENSE", ".dockerignore"):
        shutil.copy2(ROOT / name, work / name)
    for name in ("deploy", "sysadmin_toolkit"):
        shutil.copytree(ROOT / name, work / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    private = work / "private"
    initialize(private / "config", password)
    (private / "models").mkdir()
    (private / "secrets").mkdir()
    for name in ("postgres-admin.txt", "inventory-db.txt", "session.txt"):
        (private / "secrets" / name).write_text(secrets.token_urlsafe(32), encoding="utf-8")
    # Temporary parent is private; only disposable fixture files need to be
    # readable by the different non-root container UIDs via the mounts.
    (private / "config").chmod(0o755)
    for path in list((private / "config").iterdir()) + list((private / "secrets").iterdir()):
        path.chmod(0o644)
    env = dict(os.environ, INVENTORY_HOST=host, INVENTORY_BIND="127.0.0.1",
               INVENTORY_HTTPS_PORT=str(port), INVENTORY_MODEL="", INVENTORY_MODEL_MANIFEST="",
               INVENTORY_CATEGORIES_CONFIG="", INVENTORY_OCR_LANG="eng")
    project = "s1ark-smoke-" + secrets.token_hex(6)
    command = ["docker", "compose", "-p", project, "-f", str(work / "deploy/compose.yaml")]

    def compose(*args, **kwargs):
        return subprocess.run(command + list(args), cwd=work, env=env, **kwargs)

    root_cert = work / "root.crt"
    cookie = work / "cookies.txt"
    url = f"https://{host}:{port}"

    def request(path, *args, expected=200):
        response = subprocess.run(
            ["curl", "--silent", "--show-error", "--noproxy", "*", "--max-time", "15",
             "--resolve", f"{host}:{port}:127.0.0.1", "--cacert", str(root_cert),
             "--cookie-jar", str(cookie), "--cookie", str(cookie),
             "--write-out", "\n%{http_code}", *args, url + path],
            cwd=work, capture_output=True, check=True,
        ).stdout
        body, code = response.rsplit(b"\n", 1)
        if int(code) != expected:
            raise RuntimeError(f"{path}: HTTP {code.decode()} (expected {expected})")
        return body

    def csrf(html):
        match = re.search(rb'name="csrf-token" content="([^"]+)"', html)
        if not match:
            raise RuntimeError("Missing CSRF token")
        return "X-CSRF-Token: " + match.group(1).decode()

    try:
        compose("config", "--quiet", check=True, timeout=30)
        compose("up", "--build", "-d", check=True, timeout=600)
        # Caddy generates its private root inside the disposable project.
        for _ in range(45):
            result = compose("cp", "proxy:/data/caddy/pki/authorities/local/root.crt",
                             str(root_cert), capture_output=True, timeout=15)
            if result.returncode == 0:
                try:
                    html = request("/login", "--dump-header", str(work / "headers.txt"))
                    break
                except (subprocess.CalledProcessError, RuntimeError):
                    pass
            time.sleep(2)
        else:
            raise RuntimeError("HTTPS login endpoint did not become ready")
        headers = (work / "headers.txt").read_text().lower()
        assert "strict-transport-security:" in headers
        assert "set-cookie:" in headers and "secure" in headers and "httponly" in headers
        request("/api/assets", expected=401)
        login = work / "login.json"
        login.write_text(json.dumps({"username": "demo-admin", "password": password, "provider": "local"}))
        login.chmod(stat.S_IRUSR | stat.S_IWUSR)
        request("/api/login", "-H", csrf(html), "-H", "Content-Type: application/json",
                "--data-binary", "@" + str(login))
        token = csrf(request("/capture?lang=ru"))
        label = ROOT / "examples" / "synthetic-label.png"
        request("/api/capture", "-H", token,
                "-F", f"label=@{label};type=image/png",
                "-F", "capture_mode=it", "-F", "site_id=demo-a", "-F", "room=Room 101",
                "-F", "usage=used", "-F", "condition=working", "-F", "asset_id=HTTPS-001",
                "-F", "kind=computer", "-F", "name=Synthetic lab computer", expected=201)
        rows = json.loads(request("/api/capture"))
        assert len(rows) == 1 and rows[0]["operator"] == "local:demo-admin"
        assert rows[0]["status"] == "confirmed"
        assert request("/api/capture/" + rows[0]["id"] + "/label") == label.read_bytes()
        assets = json.loads(request("/api/assets"))
        assert len(assets) == 1 and assets[0]["asset_id"] == "HTTPS-001"
        assert request("/api/export.xlsx").startswith(b"PK")
        request("/api/logout", "-X", "POST", "-H", token)
        request("/api/assets", expected=401)
        print("PASS: verified TLS, secure cookie, login, PostgreSQL capture, evidence, XLSX, logout")
    finally:
        # Only the randomly named project and its disposable volumes are removed.
        compose("down", "--volumes", "--remove-orphans", check=True, timeout=90)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18443)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose an unprivileged test port")
    if not shutil.which("docker") or not shutil.which("curl"):
        parser.error("Docker Compose and curl are required")
    with tempfile.TemporaryDirectory(prefix="s1ark-compose-smoke-") as directory:
        smoke(Path(directory), args.port)


if __name__ == "__main__":
    main()
