"""Prepare and manage an isolated, synthetic HTTPS inventory lab."""
import argparse
import getpass
import ipaddress
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.core import InputError
from scripts.run_inventory_lab import initialize

LAB = ROOT / "private" / "https-lab"
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def settings(host, bind, port, language, project):
    try:
        if not isinstance(bind, str):
            raise ValueError("Invalid address type")
        address = ipaddress.IPv4Address(bind)
    except (ValueError, TypeError) as exc:
        raise InputError("Use an explicit private IPv4 address or 127.0.0.1") from exc
    if str(address) != "127.0.0.1" and not any(address in net for net in PRIVATE_NETS):
        raise InputError("Use an explicit private IPv4 address or 127.0.0.1")
    # For phones, a certificate for the exact bind IP avoids local DNS setup.
    # Otherwise accept only an explicitly synthetic .test DNS hostname.
    if not isinstance(host, str):
        raise InputError("Use a .test name or the exact private bind IPv4")
    try:
        host_address = ipaddress.IPv4Address(host)
    except ValueError:
        if (len(host) > 253 or not host.endswith(".test")
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in host.split("."))):
            raise InputError("Use a lowercase .test name or the exact private bind IPv4")
    else:
        if host_address != address:
            raise InputError("The IP hostname must match the private bind IPv4")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise InputError("Choose an unprivileged HTTPS port")
    if language not in ("eng", "eng+rus"):
        raise InputError("Choose eng or eng+rus")
    if not isinstance(project, str) or not re.fullmatch(r"s1ark-lab-[0-9a-f]{12}", project):
        raise InputError("Invalid isolated lab project name")
    return dict(host=host, bind=str(address), port=port, language=language, project=project)


def prepare(directory, password, *, host="inventory.test", bind="127.0.0.1",
            port=18443, language="eng+rus"):
    config = settings(host, bind, port, language, "s1ark-lab-" + secrets.token_hex(6))
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise InputError("Password must contain 12–256 characters")
    if importlib.util.find_spec("flask") is None:
        raise InputError('Install the web extra: python -m pip install ".[web]"')
    # Never overwrite or reconfigure an existing deployment. Partial setup also
    # fails closed, leaving the operator to inspect the new directory.
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in ("pyproject.toml", "README.md", "LICENSE", ".dockerignore"):
        shutil.copy2(ROOT / name, directory / name)
    for name in ("deploy", "sysadmin_toolkit"):
        shutil.copytree(ROOT / name, directory / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    private = directory / "private"
    initialize(private / "config", password)
    (private / "models").mkdir()
    (private / "secrets").mkdir()
    for name in ("postgres-admin.txt", "inventory-db.txt", "session.txt"):
        with (private / "secrets" / name).open("x", encoding="utf-8") as file:
            file.write(secrets.token_urlsafe(32))
    # A private 0700 lab parent protects host-side files. Mounted synthetic
    # secrets/config must be readable by the different unprivileged container UIDs.
    (private / "config").chmod(0o755)
    for path in list((private / "config").iterdir()) + list((private / "secrets").iterdir()):
        path.chmod(0o644)
    with (directory / "lab.json").open("x", encoding="utf-8") as file:
        json.dump(config, file, indent=2)
    return config


def compose_environment(config):
    # Explicitly override the supported deployment variables, so shell variables
    # from another installation cannot publish this lab to an unintended address.
    inherited = {key: value for key, value in os.environ.items()
                 if not key.startswith("COMPOSE_")}
    return dict(inherited, INVENTORY_HOST=config["host"], INVENTORY_BIND=config["bind"],
                INVENTORY_HTTPS_PORT=str(config["port"]), INVENTORY_OCR_LANG=config["language"],
                INVENTORY_MODEL="", INVENTORY_MODEL_MANIFEST="", INVENTORY_CATEGORIES_CONFIG="")


def compose_command(directory, config):
    return ["docker", "compose", "-p", config["project"],
            "-f", str(directory / "deploy/compose.yaml")]


def read_settings(directory):
    with (directory / "lab.json").open(encoding="utf-8") as file:
        config = json.load(file)
    if not isinstance(config, dict) or set(config) != {"host", "bind", "port", "language", "project"}:
        raise InputError("Invalid lab settings")
    return settings(**config)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("prepare", help="Create fresh private lab files only")
    setup.add_argument("--host", default="inventory.test",
                       help="Synthetic .test hostname or the same private IPv4 as --bind")
    setup.add_argument("--bind", default="127.0.0.1")
    setup.add_argument("--port", type=int, default=18443)
    setup.add_argument("--ocr-lang", choices=("eng", "eng+rus"), default="eng+rus")
    commands.add_parser("up", help="Start this lab only")
    commands.add_parser("down", help="Stop this lab without deleting its volumes")
    commands.add_parser("cert", help="Export the lab public root certificate")
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            if LAB.exists():
                raise InputError("Lab already exists; use up or inspect its files")
            if not sys.stdin.isatty():
                raise InputError("Run prepare in an interactive terminal")
            password = getpass.getpass("Set synthetic demo-admin password: ")
            if password != getpass.getpass("Confirm password: "):
                raise InputError("Passwords do not match")
            config = prepare(LAB, password, host=args.host, bind=args.bind,
                             port=args.port, language=args.ocr_lang)
            del password
            print("Created private synthetic lab. Run this script with up to start it.")
        else:
            config = read_settings(LAB)
            if not shutil.which("docker"):
                raise InputError("Docker Compose must be installed")
            command = compose_command(LAB, config)
            if args.action == "up":
                action = ["up", "--build", "-d"]
            elif args.action == "down":
                action = ["down"]
            else:
                target = LAB / "root.crt"
                if target.exists():
                    raise InputError("root.crt already exists; inspect it before re-export")
                action = ["cp", "proxy:/data/caddy/pki/authorities/local/root.crt", str(target)]
            subprocess.run(command + action, cwd=LAB, env=compose_environment(config),
                           check=True)
            if args.action == "cert":
                print("Public lab root certificate exported to private/https-lab/root.crt")
        if args.action in ("prepare", "up"):
            print(f"https://{config['host']}:{config['port']}/capture?lang=ru (demo-admin)")
        return 0
    except InputError as exc:
        print(f"Lab operation failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError, ValueError, ImportError) as exc:
        # Never print secret values or raw subprocess output captured from config.
        print(f"Lab operation failed ({type(exc).__name__}). Check setup and Docker status.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
