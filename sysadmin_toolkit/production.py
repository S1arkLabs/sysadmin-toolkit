"""Private WSGI application factory for the HTTPS reverse-proxy deployment."""
import os
import re
from pathlib import Path
from .core import InputError
from .web import create_app


def read_secret(path_variable, *, minimum):
    name = os.environ.get(path_variable)
    if not name:
        raise InputError(f"Configure {path_variable}")
    try:
        value = Path(name).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise InputError(f"Cannot read {path_variable}") from exc
    if len(value) < minimum:
        raise InputError(f"{path_variable} is too short")
    return value


def create_production_app():
    from psycopg.conninfo import make_conninfo
    host = os.environ.get("INVENTORY_HOST", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host):
        raise InputError("Set the public inventory hostname")
    config = os.environ.get("INVENTORY_AUTH_CONFIG")
    sites = os.environ.get("INVENTORY_SITES_CONFIG")
    if not config or not sites:
        raise InputError("Authentication and site configuration are required")
    secret = read_secret("INVENTORY_SESSION_SECRET_FILE", minimum=32)
    password = read_secret("INVENTORY_DB_PASSWORD_FILE", minimum=16)
    dsn = make_conninfo(host=os.environ.get("INVENTORY_DB_HOST", "db"),
                        dbname=os.environ.get("INVENTORY_DB_NAME", "inventory"),
                        user=os.environ.get("INVENTORY_DB_USER", "inventory"),
                        password=password)
    model = os.environ.get("INVENTORY_MODEL") or None
    return create_app(None, model, sites=sites, auth_config=config, postgres_dsn=dsn,
                      server_config={"host":host,"secret":secret},
                      model_manifest=os.environ.get("INVENTORY_MODEL_MANIFEST") or None, start_worker=True,categories=os.environ.get("INVENTORY_CATEGORIES_CONFIG") or None,ocr_lang=os.environ.get("INVENTORY_OCR_LANG","eng"))
