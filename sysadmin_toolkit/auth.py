"""Opt-in local authentication and verified LDAPS for the loopback prototype."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import ssl
import time
from pathlib import Path
from urllib.parse import unquote

from flask import abort, g, jsonify, redirect, render_template, request, session

from .core import InputError

ROLES = frozenset({"collector", "viewer", "auditor", "admin"})
USER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
SESSION_SECONDS = 8 * 3600
WINDOW_SECONDS = 300
# Password records use fixed scrypt parameters, random salts, constant-time checks.
def hash_password(password, salt=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise InputError("Password must contain 12–256 characters")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$" + base64.urlsafe_b64encode(salt + digest).decode()


def check_password(password, encoded):
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        return False
    try:
        algorithm, value = encoded.split("$", 1)
        raw = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
        if algorithm != "scrypt" or len(raw) != 48:
            return False
        digest = hashlib.scrypt(password.encode(), salt=raw[:16], n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest, raw[16:])
    except (TypeError, ValueError, AttributeError):
        return False


def role_set(values):
    if not isinstance(values, list) or not values or any(not isinstance(x, str) or x not in ROLES for x in values):
        raise InputError("Invalid or missing authentication roles")
    return sorted(set(values))


def load_auth(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError("Cannot load authentication configuration") from exc
    if not isinstance(data, dict) or set(data) - {"local_users", "ldap"}:
        raise InputError("Unexpected authentication configuration")
    users = data.get("local_users", {})
    if not isinstance(users, dict):
        raise InputError("local_users must be an object")
    local = {}
    for username, info in users.items():
        if not USER.fullmatch(username) or not isinstance(info, dict) or username.casefold() in local:
            raise InputError("Invalid local user")
        display = info.get("display_name", username)
        encoded = info.get("password_hash")
        try:
            prefix, value = encoded.split("$", 1)
            raw = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
            if prefix != "scrypt" or len(raw) != 48:
                raise ValueError()
        except (ValueError, AttributeError, TypeError) as exc:
            raise InputError("Local account requires a valid scrypt password hash") from exc
        if not isinstance(display, str) or not 1 <= len(display) <= 128 or any(ord(c) < 32 for c in display):
            raise InputError("Invalid display name")
        local[username.casefold()] = {"display_name": display, "password_hash": encoded,
                                     "roles": role_set(info.get("roles"))}
    ldap = data.get("ldap")
    if ldap is not None:
        required={"host", "domain", "base_dn", "ca_file", "groups"}
        if not isinstance(ldap, dict) or not required <= set(ldap) or set(ldap)-required-{"port"}:
            raise InputError("LDAPS requires host, domain, base_dn, ca_file and groups")
        port=ldap.get("port",636)
        if type(port) is not int or not 1<=port<=65535:
            raise InputError("Invalid LDAPS port")
        ldap["port"]=port
        for field in ("host", "domain"):
            if not isinstance(ldap[field], str) or not re.fullmatch(r"[A-Za-z0-9.-]+", ldap[field]):
                raise InputError("Invalid LDAPS host or UPN domain")
        if not isinstance(ldap["base_dn"], str) or not ldap["base_dn"] or not isinstance(ldap["ca_file"], str):
            raise InputError("LDAPS requires an explicit CA file and base DN")
        ca = Path(ldap["ca_file"])
        if not ca.is_absolute():
            ca = Path(path).resolve().parent / ca
        if not ca.is_file():
            raise InputError("LDAPS CA file not found")
        ldap["ca_file"] = str(ca)
        if not isinstance(ldap["groups"], dict) or not ldap["groups"]:
            raise InputError("LDAPS requires explicit group mappings")
        normalized = {}
        for dn, roles in ldap["groups"].items():
            if not isinstance(dn, str) or not dn.strip():
                raise InputError("Invalid LDAP group DN")
            normalized[dn.casefold()] = role_set(roles)
        ldap["groups"] = normalized
    if not local and ldap is None:
        raise InputError("Configure at least one authentication provider")
    return {"local_users": local, "ldap": ldap}


def ldap_identity(config, username, password):
    """Bind as the named user over LDAPS, read direct AD groups, fail closed."""
    from ldap3 import Server, Connection, Tls, SUBTREE, NONE
    from ldap3.core.exceptions import LDAPException
    from ldap3.utils.conv import escape_filter_chars
    if not USER.fullmatch(username) or not password or len(password) > 256:
        return None
    conn = None
    try:
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=config["ca_file"],
                  valid_names=[config["host"]], sni=config["host"])
        server = Server(config["host"], port=config.get("port",636), use_ssl=True, tls=tls, get_info=NONE, connect_timeout=5)
        conn = Connection(server, user=username + "@" + config["domain"], password=password,
                          receive_timeout=5, auto_referrals=False, raise_exceptions=True)
        if not conn.bind():
            return None
        escaped = escape_filter_chars(username)
        domain_upn = escape_filter_chars(username + "@" + config["domain"])
        query = f"(&(objectCategory=person)(objectClass=user)(sAMAccountName={escaped})(userPrincipalName={domain_upn}))"
        if not conn.search(config["base_dn"], query, search_scope=SUBTREE,
                           attributes=["displayName", "memberOf", "sAMAccountName", "userPrincipalName"], size_limit=2, time_limit=5):
            return None
        if len(conn.entries) != 1:
            return None
        entry = conn.entries[0].entry_attributes_as_dict
        # Do not trust a successful search alone: verify the returned identity.
        expected_upn=(username+"@"+config["domain"]).casefold()
        sam=entry.get("sAMAccountName") or []
        upn=entry.get("userPrincipalName") or []
        if len(sam)!=1 or len(upn)!=1 or str(sam[0]).casefold()!=username.casefold() or str(upn[0]).casefold()!=expected_upn:
            return None
        groups = entry.get("memberOf", [])
        roles = sorted({role for dn in groups for role in config["groups"].get(str(dn).casefold(), [])})
        if not roles:
            return None
        display = str((entry.get("displayName") or [username])[0])[:128]
        return {"id": "ad:" + username.casefold(), "display_name": display, "roles": roles}
    except (LDAPException, OSError, ValueError):
        return None
    finally:
        if conn:
            try:
                conn.unbind()
            except (LDAPException, OSError):
                pass
            finally:
                # A failed TLS or bind can leave a socket on the connection.
                sock=getattr(conn,"socket",None)
                if sock is not None:
                    try: sock.close()
                    except OSError: pass


def authenticate(config, username, password, provider):
    if not isinstance(username, str) or not USER.fullmatch(username) or not isinstance(password, str):
        return None
    if provider == "local":
        info = config["local_users"].get(username.casefold())
        if info and check_password(password, info["password_hash"]):
            return {"id": "local:" + username.casefold(), "display_name": info["display_name"],
                    "roles": info["roles"]}
        # Unknown account does equivalent password computation to reduce timing differences.
        if not info:
            check_password(password, _DUMMY_HASH)
    elif provider == "ldap" and config["ldap"]:
        return ldap_identity(config["ldap"], username, password)
    return None


_DUMMY_HASH = hash_password("not-a-real-password")


def allowed(identity, roles):
    return bool(set(identity["roles"]).intersection(set(roles) | {"admin"}))


def install_auth(app, registry, config):
    """Add server-side login sessions and role checks. Existing demo stays isolated."""
    with registry.connect() as conn:
        registry.lock(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY, identity TEXT NOT NULL, expires BIGINT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS login_attempts (
            bucket TEXT NOT NULL, attempted_at BIGINT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS login_attempts_bucket ON login_attempts(bucket, attempted_at)")

    def token_hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def revoke():
        token = session.get("auth")
        if token:
            with registry.connect() as conn:
                conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash(token),))
        session.clear()

    @app.before_request
    def authorize():
        path = request.path
        if path in ("/login", "/api/login", "/capture/offline-worker.js") or path.startswith("/static/"):
            return None
        token = session.get("auth")
        identity = None
        if token:
            with registry.connect() as conn:
                row = conn.execute("SELECT identity FROM auth_sessions WHERE token_hash=? AND expires>?",
                                   (token_hash(token), int(time.time()))).fetchone()
            if row:
                identity = json.loads(row["identity"])
        if not identity:
            return (jsonify(error="Authentication required"), 401) if path.startswith("/api/") else redirect("/login")
        g.identity = identity
        expected_operator = request.headers.get("X-Inventory-Operator")
        if expected_operator is not None and unquote(expected_operator) != identity["id"]:
            return jsonify(error="The signed-in operator changed; reload the page",code="operator_changed"),409
        if path in ("/api/logout", "/api/me"):
            return None
        if path == "/capture" or path.startswith("/api/capture"):
            # Collector can submit and view only their own observations.
            roles = {"collector", "auditor"} if request.method != "GET" else {"collector", "viewer", "auditor"}
        elif path == "/campaigns" or path.startswith("/api/campaigns"):
            roles = {"collector", "viewer", "auditor"} if path == "/api/campaigns" and request.method == "GET" else {"auditor"}
        elif path == "/" or path.startswith("/api/assets") or path.startswith("/api/export") or path == "/api/analyze":
            roles = {"viewer", "auditor"} if request.method == "GET" else {"auditor"}
        else:
            abort(404)
        if not allowed(identity, roles):
            if path == "/" and allowed(identity, {"collector"}):
                return redirect("/capture")
            abort(403)

    @app.get("/login")
    def login_page():
        session.setdefault("csrf", secrets.token_hex(32))
        return render_template("login.html", csrf=session["csrf"], local=bool(config["local_users"]), ldap=bool(config["ldap"]))

    @app.post("/api/login")
    def login():
        data = request.get_json()
        if not isinstance(data, dict):
            raise InputError("Expected login details")
        username, password, provider = data.get("username"), data.get("password"), data.get("provider")
        if not isinstance(username, str) or not USER.fullmatch(username) or not isinstance(password, str) or not 1 <= len(password) <= 256:
            return jsonify(error="Invalid credentials or access not granted"), 401
        now = int(time.time())
        buckets = ("account:" + username.casefold(), "ip:" + (request.remote_addr or "unknown"))
        # Reserve a slot atomically before doing relatively expensive password verification.
        with registry.connect() as conn:
            registry.lock(conn)
            conn.execute("DELETE FROM login_attempts WHERE attempted_at<=?", (now - WINDOW_SECONDS,))
            conn.execute("DELETE FROM auth_sessions WHERE expires<=?", (now,))
            for bucket, max_attempts in zip(buckets, (8, 40)):
                if conn.execute("SELECT COUNT(*) AS n FROM login_attempts WHERE bucket=?", (bucket,)).fetchone()["n"] >= max_attempts:
                    return jsonify(error="Too many login attempts; try again later"), 429
            conn.executemany("INSERT INTO login_attempts VALUES (?,?)", [(b, now) for b in buckets])
        identity = authenticate(config, username, password, provider)
        if identity is None:
            return jsonify(error="Invalid credentials or access not granted"), 401
        revoke()
        token = secrets.token_urlsafe(32)
        with registry.connect() as conn:
            conn.execute("INSERT INTO auth_sessions VALUES (?,?,?)",
                         (token_hash(token), json.dumps(identity), now + SESSION_SECONDS))
        session["auth"] = token
        session["csrf"] = secrets.token_hex(32)
        return jsonify(redirect="/" if allowed(identity, {"viewer", "auditor"}) else "/capture")

    @app.post("/api/logout")
    def logout():
        revoke()
        return jsonify(redirect="/login")

    @app.get("/api/me")
    def me():
        return jsonify(g.identity)
