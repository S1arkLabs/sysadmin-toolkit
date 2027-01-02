"""One-shot real Samba AD LDAPS acceptance; isolated disposable container only."""
import io
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DOMAIN = "inventory.test"
BASE = "DC=inventory,DC=test"
SMB = Path("/etc/samba/smb.conf")
GROUPS = {role: f"Inventory-{role}" for role in ("collector", "viewer", "auditor", "admin")}
USERS = {
    "collector-a": ["collector"], "collector-b": ["collector"],
    "viewer-a": ["viewer"], "auditor-a": ["auditor"], "admin-a": ["admin"],
    "multi-a": ["collector", "viewer"], "outsider-a": [], "disabled-a": ["collector"],
}


def validate_isolation():
    if (os.environ.get("S1ARK_ISOLATED_SAMBA") != "1" or not Path("/.dockerenv").exists()
            or {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}):
        raise RuntimeError("Run only inside the disposable Docker lab with --network none")


def password():
    return "CiA9!" + secrets.token_urlsafe(24)


def run_command(args, private_values):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=180, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{args[0]} timed out") from None
    if result.returncode:
        # Provisioning diagnostics can be useful; redact all generated secrets.
        output = result.stdout
        for value in private_values:
            output = output.replace(value, "[redacted]")
        raise RuntimeError(f"{args[0]} failed: {output[-2500:]}")


def provision(work, passwords, admin_password):
    private_values = [admin_password, *passwords.values()]
    # The package installs a default non-AD config. Never do this outside the
    # fresh, networkless test container (checked before calling this function).
    # Samba excludes loopback when discovering a DC address. Add a dummy
    # interface wholly inside the networkless namespace; it has no peer or
    # gateway, and cannot reach the host or external networks.
    run_command(["ip", "link", "add", "lab0", "type", "dummy"], private_values)
    run_command(["ip", "addr", "add", "192.0.2.10/32", "dev", "lab0"], private_values)
    run_command(["ip", "link", "set", "lab0", "up"], private_values)
    SMB.unlink(missing_ok=True)
    run_command(["samba-tool", "domain", "provision", "--realm=INVENTORY.TEST",
                 "--domain=INVENTORY", "--server-role=dc", "--dns-backend=SAMBA_INTERNAL",
                 "--host-name=dc", "--host-ip=192.0.2.10",
                 "--adminpass=" + admin_password], private_values)
    ca, key = work / "ca.pem", work / "server.key"
    cert = work / "server.pem"
    # Self-signed test server certificate trusted only by the lab client.
    run_command(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                 "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                 "-keyout", str(key), "-out", str(cert)], private_values)
    key.chmod(0o600)
    ca.write_bytes(cert.read_bytes())
    wrong_ca = work / "untrusted.pem"
    run_command(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                 "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                 "-keyout", str(work / "untrusted.key"), "-out", str(wrong_ca)], private_values)
    config = SMB.read_text(encoding="utf-8")
    config = config.replace("[global]", "[global]\n"
                            "    interfaces = lo lab0\n    bind interfaces only = yes\n"
                            "    tls enabled = yes\n"
                            f"    tls cafile = {ca}\n    tls certfile = {cert}\n"
                            f"    tls keyfile = {key}\n"
                            "    ldap server require strong auth = yes\n", 1)
    SMB.write_text(config, encoding="utf-8")
    for group in GROUPS.values():
        run_command(["samba-tool", "group", "add", group], private_values)
    for user, roles in USERS.items():
        run_command(["samba-tool", "user", "create", user, passwords[user],
                     "--use-username-as-cn"], private_values)
        for role in roles:
            run_command(["samba-tool", "group", "addmembers", GROUPS[role], user], private_values)
    run_command(["samba-tool", "user", "disable", "disabled-a"], private_values)
    return ca, wrong_ca


def wait_ready(process, ca):
    context = ssl.create_default_context(cafile=str(ca))
    for _ in range(60):
        if process.poll() is not None:
            raise RuntimeError("Samba stopped before LDAPS became ready")
        try:
            with socket.create_connection(("127.0.0.1", 636), timeout=1) as conn:
                with context.wrap_socket(conn, server_hostname="localhost"):
                    return
        except (OSError, ssl.SSLError):
            time.sleep(1)
    raise RuntimeError("Trusted LDAPS did not become ready")


def verify(work, ca, wrong_ca, passwords):
    from ldap3 import Server, Connection, Tls, NONE
    from sysadmin_toolkit.auth import load_auth, ldap_identity
    from sysadmin_toolkit.web import create_app

    auth_file = work / "auth.json"
    auth_file.write_text(json.dumps({"ldap": {
        "host": "localhost", "domain": DOMAIN, "base_dn": BASE, "ca_file": str(ca),
        "groups": {f"CN={group},CN=Users,{BASE}": [role] for role, group in GROUPS.items()}
    }}), encoding="utf-8")
    config = load_auth(auth_file)["ldap"]

    for user, expected in USERS.items():
        actual = ldap_identity(config, user, passwords[user])
        if not expected or user == "disabled-a":
            assert actual is None, f"Unexpected grant for {user}"
        else:
            assert actual and actual["id"] == "ad:" + user, f"Directory login failed for {user}"
            assert set(actual["roles"]) == set(expected), f"Incorrect role mapping for {user}"

    # Prove outsider has working credentials, so denial is due to lack of mapped roles.
    tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=str(ca),
              valid_names=["localhost"], sni="localhost")
    conn = Connection(Server("localhost", use_ssl=True, tls=tls, get_info=NONE,
                             connect_timeout=5),
                      user="outsider-a@" + DOMAIN, password=passwords["outsider-a"],
                      raise_exceptions=True, auto_referrals=False, receive_timeout=5)
    try:
        assert conn.bind(), "Outsider positive control failed"
    finally:
        conn.unbind()
    assert ldap_identity(config, "collector-a", password()) is None
    assert ldap_identity(dict(config, ca_file=str(wrong_ca)), "collector-a",
                         passwords["collector-a"]) is None
    assert ldap_identity(dict(config, host="127.0.0.1"), "collector-a",
                         passwords["collector-a"]) is None
    print("PASS: real LDAPS binds, direct and multiple groups, disabled/unassigned/wrong-password denial, TLS trust and name")

    app = create_app(work / "registry.sqlite3", auth_config=auth_file)

    def csrf(client, path):
        match = re.search(rb'name="csrf-token" content="([^"]+)"', client.get(path).data)
        assert match, f"Missing CSRF token for {path}"
        return {"X-CSRF-Token": match.group(1).decode()}

    def login(user, expected=200):
        client = app.test_client()
        result = client.post("/api/login", json={"username": user, "password": passwords[user],
                             "provider": "ldap"}, headers=csrf(client, "/login"))
        assert result.status_code == expected, f"HTTP login: {user}, status {result.status_code}"
        if expected == 200:
            assert client.get("/api/me").json["id"] == "ad:" + user
        return client

    collector, other = login("collector-a"), login("collector-b")
    viewer, auditor, admin = login("viewer-a"), login("auditor-a"), login("admin-a")
    login("outsider-a", 401)
    login("disabled-a", 401)
    photo = (ROOT / "examples/synthetic-label.png").read_bytes()
    response = collector.post("/api/capture", headers=csrf(collector, "/capture"), data={
        "asset_id": "LAB-AD-001", "kind": "computer", "name": "Synthetic device",
        "capture_mode": "it", "site_id": "demo", "usage": "used", "condition": "working",
        "label": (io.BytesIO(photo), "label.png"),
    })
    assert response.status_code == 201, f"Capture status {response.status_code}"
    rows = collector.get("/api/capture").json
    assert len(rows) == 1 and rows[0]["operator"] == "ad:collector-a"
    evidence = "/api/capture/" + rows[0]["id"] + "/label"
    assert collector.get(evidence).data == photo
    assert collector.get("/api/assets").status_code == 403
    assert other.get("/api/capture").json == []
    assert other.get(evidence).status_code == 404
    assert viewer.get(evidence).data == photo
    assert viewer.post("/api/assets", json={}, headers=csrf(viewer, "/")).status_code == 403
    for client in (auditor, admin):
        assert client.get("/api/assets").status_code == 200
        assert client.get("/api/export.xlsx").status_code == 200
    assert collector.post("/api/logout", headers=csrf(collector, "/capture")).status_code == 200
    assert collector.get("/api/me").status_code == 401
    print("PASS: real directory login, capture identity, evidence isolation, roles and logout")


def main():
    validate_isolation()
    passwords = {user: password() for user in USERS}
    admin_password = password()
    with tempfile.TemporaryDirectory(prefix="s1ark-samba-") as directory:
        work = Path(directory)
        ca, wrong_ca = provision(work, passwords, admin_password)
        with (work / "samba.log").open("w+") as log:
            process = subprocess.Popen(["samba", "-i", "--debug-stdout", "-s", str(SMB)],
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_ready(process, ca)
                verify(work, ca, wrong_ca, passwords)
            except Exception:
                log.seek(0)
                output = log.read()
                for value in [admin_password, *passwords.values()]:
                    output = output.replace(value, "[redacted]")
                print(output[-3000:], file=sys.stderr)
                raise
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
