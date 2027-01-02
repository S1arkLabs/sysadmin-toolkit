"""Loopback-only inventory web application; optional Flask dependencies."""
import csv
import io
import re
import secrets
import shutil
import sqlite3
import tempfile
from pathlib import Path

from flask import Flask, abort, g, jsonify, render_template, request, send_file, session
from PIL import Image, UnidentifiedImageError
from werkzeug.exceptions import HTTPException

from . import __version__
from .core import InputError, INVENTORY_COLUMNS, load_csv
from .detection import EquipmentDetector
from .vision import IMAGE_EXTENSIONS, recognize, match_photo, extract_label_fields, analyze_label, normalize_macs
from .storage import StorageError, StorageIntegrityError, postgres_connection, sqlite_connection

DETAIL_FIELDS = ("manufacturer", "model", "description", "mac_addresses")
STATE_DEFAULTS = {"property_category": "", "quantity": "1", "usage": "", "condition": "", "site_id": ""}
STATE_FIELDS = tuple(STATE_DEFAULTS)
FIELDS = (*INVENTORY_COLUMNS, "serial_number", *DETAIL_FIELDS, *STATE_FIELDS)
KINDS = ("computer", "laptop", "display_candidate", "monitor", "printer", "thin-client",
         "server", "nas", "network", "cell_phone", "telephone", "keyboard", "mouse", "desk", "chair", "other")
LIMIT = 20 * 1024 * 1024
MAX_PIXELS = 40_000_000


def validate_asset(payload):
    if not isinstance(payload, dict) or set(payload) - set(FIELDS):
        raise InputError("Expected inventory fields only")
    result = {}
    for key in FIELDS:
        value = payload.get(key, STATE_DEFAULTS.get(key, ""))
        if not isinstance(value, str) or len(value) > (2000 if key == "description" else 250) or any(ord(c) < 32 and not (key == "description" and c in "\n\r") for c in value):
            raise InputError(f"Invalid value in {key}")
        result[key] = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}", result["asset_id"]):
        raise InputError("Asset ID must contain 1–64 letters, digits, dots, underscores, slashes or hyphens")
    if result["kind"] not in KINDS:
        raise InputError("Choose a supported equipment type")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{0,64}", result["property_category"]) or not re.fullmatch(r"[a-zA-Z0-9_-]{0,64}", result["site_id"]):
        raise InputError("Invalid property category or site ID")
    if not re.fullmatch(r"[1-9][0-9]{0,5}", result["quantity"]):
        raise InputError("Quantity must be 1–999999")
    if result["usage"] not in ("", "used", "unused") or result["condition"] not in ("", "working", "broken", "unknown"):
        raise InputError("Invalid usage or condition")
    if result["property_category"] == "it" and result["quantity"] != "1":
        raise InputError("IT equipment is tracked individually")
    result["mac_addresses"]=normalize_macs(result["mac_addresses"])
    if not result["name"]:
        raise InputError("Equipment name is required")
    return result


class Registry:
    def __init__(self, path, *, postgres_dsn=None):
        self.postgres_dsn = postgres_dsn
        self.path = None if postgres_dsn else Path(path).resolve()
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            self.lock(conn)
            conn.execute("""CREATE TABLE IF NOT EXISTS assets (
                asset_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL, name TEXT NOT NULL,
                location TEXT NOT NULL, address TEXT NOT NULL, serial_number TEXT NOT NULL
            )""")
            self.ensure_details(conn, "assets")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS assets_id_ci ON assets(lower(asset_id))")

    def ensure_details(self, conn, table):
        if table not in ("assets", "observations"):
            raise ValueError("Invalid metadata table")
        if self.postgres_dsn:
            existing = {row["column_name"] for row in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?", (table,))}
        else:
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        fields = {**dict.fromkeys(DETAIL_FIELDS, ""), **STATE_DEFAULTS}
        if table == "observations":
            fields.pop("site_id")
            fields.update(client_key="", client_fingerprint="", barcode_summary="", capture_mode="legacy", campaign_id="", extra_mime="", extra_sha256="", status="confirmed", resolved_by="", resolved_at="", job_started="", job_claim="", job_error="")
        if table == "observations" and "extra" not in existing:
            conn.execute("ALTER TABLE observations ADD COLUMN extra BYTEA")
        for field, default in fields.items():
            if field not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT '{default}'")

    def connect(self):
        return postgres_connection(self.postgres_dsn) if self.postgres_dsn else sqlite_connection(self.path)

    def lock(self, conn):
        # Serialize compound writes on every supported backend. Never lock other databases.
        if self.postgres_dsn:
            conn.execute("SELECT pg_advisory_xact_lock(718304102)")
        else:
            conn.execute("BEGIN IMMEDIATE")

    def list(self):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM assets ORDER BY lower(asset_id)")]

    def _insert(self, conn, asset):
        conn.execute("INSERT INTO assets (" + ",".join(FIELDS) + ") VALUES (" + ",".join("?" for _ in FIELDS) + ")", tuple(asset[k] for k in FIELDS))

    def insert(self, payload):
        asset = validate_asset(payload)
        try:
            with self.connect() as conn:
                self.lock(conn)
                self._insert(conn, asset)
        except (sqlite3.IntegrityError, StorageIntegrityError) as exc:
            raise InputError("Asset ID already exists; edit the existing record") from exc
        return asset

    def update(self, asset_id, payload):
        asset = validate_asset(payload)
        if asset["asset_id"].casefold() != asset_id.casefold():
            raise InputError("Asset ID is immutable; only its metadata can be edited")
        try:
            with self.connect() as conn:
                self.lock(conn)
                existing = conn.execute("SELECT * FROM assets WHERE lower(asset_id) = lower(?)", (asset_id,)).fetchone()
                if not existing:
                    raise InputError("Asset does not exist")
                asset["asset_id"] = existing["asset_id"]
                for field in (*DETAIL_FIELDS, *STATE_FIELDS):
                    if field not in payload:
                        asset[field] = existing[field]
                fields = FIELDS[1:]
                conn.execute("UPDATE assets SET " + ",".join(f"{field}=?" for field in fields) +
                             " WHERE lower(asset_id)=lower(?)", tuple(asset[field] for field in fields) + (asset_id,))
        except (sqlite3.IntegrityError, StorageIntegrityError) as exc:
            raise InputError("Invalid asset update") from exc
        return asset

    def seed(self, path):
        rows = [validate_asset({k: row.get(k, STATE_DEFAULTS.get(k, "")) or STATE_DEFAULTS.get(k, "") for k in FIELDS})
                for row in load_csv(path, INVENTORY_COLUMNS)]
        try:
            with self.connect() as conn:
                self.lock(conn)
                if conn.execute("SELECT 1 FROM assets LIMIT 1").fetchone():
                    raise InputError("CSV import is only allowed into an empty registry")
                for asset in rows:
                    self._insert(conn, asset)
        except (sqlite3.IntegrityError, StorageIntegrityError) as exc:
            raise InputError("Duplicate asset ID in import; no rows imported") from exc


def excel_file(rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    book = Workbook()
    sheet = book.active
    sheet.title = "Inventory"
    sheet.append(list(FIELDS))
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="134E4A")
    for row_index, row in enumerate(rows, 2):
        for index, key in enumerate(FIELDS, 1):
            # Force literal string even if data begins with =, +, - or @.
            cell = sheet.cell(row=row_index, column=index)
            cell.value = row[key]
            cell.data_type = "s"
    for index, width in enumerate((20, 20, 35, 25, 22, 24, 24, 24, 65, 36, 20, 12, 16, 16, 18), 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    data = io.BytesIO()
    book.save(data)
    data.seek(0)
    return data


def create_app(database, model=None, *, import_csv=None, detector=None, sites=None, auth_config=None, postgres_dsn=None, server_config=None, model_manifest=None, start_worker=False, categories=None, ocr_lang="eng", grounding_model_dir=None, grounding_device="cpu"):
    """Create the local app or explicitly configured secure server. Model weights remain external and verified."""
    app = Flask(__name__)
    app.secret_key = secrets.token_bytes(32)
    app.config.update(MAX_CONTENT_LENGTH=3 * LIMIT + 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      TRUSTED_HOSTS=["127.0.0.1", "localhost"])
    if server_config:
        if not auth_config or not postgres_dsn:
            raise InputError("Network mode requires authentication and PostgreSQL")
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.secret_key = server_config["secret"]
        app.config.update(SESSION_COOKIE_SECURE=True, TRUSTED_HOSTS=[server_config["host"]])
        # Only the single private reverse proxy may reach this WSGI server.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    if grounding_model_dir and (model or model_manifest or detector is not None):
        raise InputError("Choose exactly one detector backend")
    if grounding_model_dir:
        from .grounding import GroundingWebDetector
        detector = GroundingWebDetector(grounding_model_dir, grounding_device)
    registry = Registry(database, postgres_dsn=postgres_dsn)
    if import_csv:
        registry.seed(import_csv)
    if model_manifest and not model:
        raise InputError("A custom manifest requires its model file")
    engine = detector if detector is not None else (EquipmentDetector(model, manifest=model_manifest) if model else None)
    has_ocr = bool(shutil.which("tesseract"))
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\+[a-z][a-z0-9_]*)*",ocr_lang):
        raise InputError("Invalid default OCR language")

    @app.before_request
    def validate_request():
        # Reject DNS rebinding even on Flask versions without trusted-host enforcement.
        if server_config:
            if not request.is_secure:
                abort(400)
        elif request.host.split(":", 1)[0].lower() not in ("127.0.0.1", "localhost"):
            abort(400)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            expected = session.get("csrf")
            supplied = request.headers.get("X-CSRF-Token", "")
            if not expected or not secrets.compare_digest(expected, supplied):
                abort(403)

    @app.after_request
    def protections(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(self), geolocation=(self), microphone=()"
        if server_config:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' blob: data:; connect-src 'self'; frame-ancestors 'none'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'")
        return response

    @app.errorhandler(InputError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(HTTPException)
    def http_error(exc):
        if request.path.startswith("/api/"):
            return jsonify(error="Image exceeds upload limit" if exc.code == 413 else exc.name), exc.code
        return exc

    @app.errorhandler(StorageError)
    @app.errorhandler(sqlite3.Error)
    def database_error(exc):
        return jsonify(error="Registry unavailable; retry after checking the database"), 503

    @app.get("/")
    def dashboard():
        session.setdefault("csrf", secrets.token_hex(32))
        return render_template("inventory.html", csrf=session["csrf"], version=__version__,
                               detector=engine is not None, detector_name=getattr(engine, "model_name", "Object detection"), ocr=has_ocr, ocr_lang=ocr_lang, kinds=KINDS, identity=g.get("identity"),
                               can_edit=not g.get("identity") or bool(set(g.identity["roles"]) & {"auditor", "admin"}),
                               can_capture=not g.get("identity") or bool(set(g.identity["roles"]) & {"collector", "auditor", "admin"}))

    @app.get("/api/assets")
    def list_assets():
        return jsonify(registry.list())

    @app.post("/api/assets")
    def add_asset():
        return jsonify(registry.insert(request.get_json())), 201

    @app.put("/api/assets/<path:asset_id>")
    def edit_asset(asset_id):
        return jsonify(registry.update(asset_id, request.get_json()))

    @app.get("/api/export.xlsx")
    def export_excel():
        return send_file(excel_file(registry.list()), as_attachment=True,
                         download_name="inventory.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.get("/api/export.csv")
    def export_csv():
        data = io.StringIO(newline="")
        writer = csv.DictWriter(data, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({k: "'" + v if v.startswith(("=", "+", "-", "@")) else v
                          for k, v in row.items()} for row in registry.list())
        return send_file(io.BytesIO(data.getvalue().encode("utf-8-sig")), as_attachment=True,
                         download_name="inventory.csv", mimetype="text/csv")

    @app.post("/api/analyze")
    def analyze():
        photo = request.files.get("image")
        run_detection = request.form.get("detection") == "true"
        run_ocr = request.form.get("ocr") == "true"
        if not photo or not photo.filename:
            raise InputError("Select an image")
        if not run_detection and not run_ocr:
            raise InputError("Choose at least one analysis method")
        if run_detection and engine is None:
            raise InputError("Object detection is not configured; launch with --model or --grounding-model-dir")
        if run_ocr and not has_ocr:
            raise InputError("Tesseract is not installed")
        suffix = Path(photo.filename).suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            raise InputError("Unsupported image format")
        with tempfile.TemporaryDirectory(prefix="s1ark-inventory-") as directory:
            path = Path(directory) / ("photo" + suffix)
            photo.save(path)
            if not 0 < path.stat().st_size <= LIMIT:
                raise InputError("Image must be nonempty and no larger than 20 MiB")
            try:
                with Image.open(path) as check:
                    if check.width * check.height > MAX_PIXELS:
                        raise InputError("Image exceeds 40 million pixels")
                    check.verify()
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
                raise InputError("Invalid or oversized image") from exc
            result = {"detection": None, "ocr": None, "review_required": True}
            if run_detection:
                try:
                    score = float(request.form.get("confidence", "0.5"))
                except ValueError as exc:
                    raise InputError("Invalid detection confidence") from exc
                result["detection"] = engine.detect(path, min_confidence=score)
                result["detection"].pop("image", None)
            if run_ocr:
                result["ocr"] = analyze_label(path,registry.list(),lang=request.form.get("lang",ocr_lang))
        return jsonify(result)

    from .capture import load_sites, register_capture
    if auth_config is not None:
        from .auth import install_auth, load_auth
        install_auth(app, registry, load_auth(auth_config))
    register_capture(app, registry, sites=load_sites(sites), kinds=KINDS,
                     validate_asset=validate_asset, engine=engine, has_ocr=has_ocr, start_worker=start_worker,categories=categories,ocr_lang=ocr_lang)
    return app


def run_web(database, model=None, *, port=8765, import_csv=None, sites=None, auth_config=None, postgres_dsn=None, model_manifest=None,categories=None,ocr_lang="eng",grounding_model_dir=None,grounding_device="cpu"):
    if not 1024 <= port <= 65535:
        raise InputError("Web port must be between 1024 and 65535")
    create_app(database, model, import_csv=import_csv, sites=sites, auth_config=auth_config, postgres_dsn=postgres_dsn, model_manifest=model_manifest, start_worker=True,categories=categories,ocr_lang=ocr_lang,grounding_model_dir=grounding_model_dir,grounding_device=grounding_device).run(
        host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
