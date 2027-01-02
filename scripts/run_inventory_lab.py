"""Start a private, authenticated loopback demo without GPU or domain access."""
import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sysadmin_toolkit.core import InputError

LAB = ROOT / "private" / "local-lab"


def write_new_json(path, value):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def initialize(directory, password):
    from sysadmin_toolkit.auth import hash_password
    encoded = hash_password(password)
    # Never overwrite an existing or partially initialized lab.
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_new_json(directory / "auth.json", {"local_users": {
        "demo-admin": {"display_name": "Demo administrator",
                       "password_hash": encoded, "roles": ["admin"]}
    }})
    write_new_json(directory / "sites.json", [
        {"id": "demo-a", "name": "Demo branch A", "latitude": 0.001,
         "longitude": 0.001, "radius_m": 100, "rooms": {"r101": "Room 101"}},
        {"id": "demo-b", "name": "Demo branch B", "latitude": 0.025,
         "longitude": 0.025, "radius_m": 150, "rooms": {"r201": "Room 201"}},
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr-lang", default="eng", help="Installed OCR languages, e.g. eng+rus")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", type=Path, help="Optional verified local YOLOX model")
    args = parser.parse_args(argv)
    try:
        from sysadmin_toolkit.auth import load_auth
        from sysadmin_toolkit.capture import load_sites
        from sysadmin_toolkit.web import run_web
    except ImportError:
        parser.exit(1, 'Install dependencies: python -m pip install ".[web,labels]"\n')
    try:
        if not 1024 <= args.port <= 65535:
            raise InputError("Web port must be between 1024 and 65535")
        if not LAB.exists():
            if not sys.stdin.isatty():
                raise InputError("First launch must run in an interactive terminal")
            password = getpass.getpass("Set demo-admin password (12–256 characters): ")
            if password != getpass.getpass("Confirm password: "):
                raise InputError("Passwords do not match")
            initialize(LAB, password)
            del password
        auth, sites = LAB / "auth.json", LAB / "sites.json"
        # Fail closed on incomplete configuration; never silently recreate accounts.
        load_auth(auth)
        load_sites(sites)
        print(f"Local lab: http://127.0.0.1:{args.port}/capture (account: demo-admin)", flush=True)
        run_web(LAB / "inventory.sqlite3", model=args.model, port=args.port,
                sites=sites, auth_config=auth, ocr_lang=args.ocr_lang)
    except (InputError, OSError) as exc:
        parser.exit(1, f"Lab not started: {exc}\n")


if __name__ == "__main__":
    main()
