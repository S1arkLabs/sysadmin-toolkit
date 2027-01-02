"""Command line interface for SysAdmin Toolkit."""
import argparse
import csv
import io
import json
import sys
from pathlib import Path

from . import __version__
from .detection import EquipmentDetector
from .vision import recognize, match_photo, build_index
from .core import InputError, INVENTORY_COLUMNS, load_csv, load_policy, plan_ou, inventory_diff


def csv_text(rows):
    # Prevent spreadsheet formula interpretation in untrusted imported values.
    def safe(value):
        return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=["name", "current_ou", "target_ou", "status", "reason"])
    writer.writeheader()
    writer.writerows({k: safe(v) for k, v in row.items()} for row in rows)
    return stream.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Review-only AD planning, inventory comparison and local machine vision")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("ad-plan", help="Plan OU moves from an exported computer list")
    plan.add_argument("--computers", required=True, type=Path)
    plan.add_argument("--policy", required=True, type=Path)
    plan.add_argument("--format", choices=("json", "csv"), default="json")
    diff = commands.add_parser("inventory-diff", help="Compare inventory snapshots")
    diff.add_argument("--before", required=True, type=Path)
    diff.add_argument("--after", required=True, type=Path)
    vision = commands.add_parser("inventory-vision", help="Recognize asset labels in photos with local LSTM OCR")
    vision.add_argument("--image", type=Path, action="append", required=True, help="Image file; repeat for a batch")
    vision.add_argument("--inventory", type=Path, required=True)
    vision.add_argument("--lang", default="eng", help="Installed Tesseract languages, e.g. eng+rus")
    vision.add_argument("--min-confidence", type=float, default=80)
    vision.add_argument("--timeout", type=int, default=30, help="Maximum OCR seconds per image")
    detect = commands.add_parser("inventory-detect", help="Detect IT equipment in photos using local YOLOX-Tiny")
    detect.add_argument("--image", type=Path, action="append", required=True, help="Image file; repeat for a batch")
    detect.add_argument("--model", type=Path, required=True, help="Verified official YOLOX-Tiny ONNX model")
    detect.add_argument("--model-manifest", type=Path, help="Verified custom model manifest")
    detect.add_argument("--min-confidence", type=float, default=0.5)
    detect.add_argument("--inventory", type=Path, help="Optionally run image-level OCR matching against inventory")
    detect.add_argument("--ocr-lang", default="eng")
    web = commands.add_parser("web", help="Run the local inventory web dashboard")
    web.add_argument("--database", type=Path, default=Path("private/inventory.sqlite3"))
    backends = web.add_mutually_exclusive_group()
    backends.add_argument("--model", type=Path, help="Pinned YOLOX-Tiny model for optional detection")
    backends.add_argument("--grounding-model-dir", type=Path, help="Pinned local Grounding DINO snapshot (pilot)")
    web.add_argument("--grounding-device", choices=("cpu", "cuda"), default="cpu")
    web.add_argument("--postgres", action="store_true", help="Use PostgreSQL via SYSADMIN_DATABASE_URL")
    web.add_argument("--auth-config", type=Path, help="Local authentication configuration JSON")
    web.add_argument("--ocr-lang", default="eng", help="Installed Tesseract languages, e.g. eng+rus")
    web.add_argument("--categories", type=Path, help="Local optional property categories JSON")
    web.add_argument("--sites", type=Path, help="Local JSON site geofences")
    web.add_argument("--model-manifest", type=Path, help="Verified custom model manifest")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--import-csv", type=Path, help="Seed an empty registry from CSV")
    for command in (plan, diff, vision, detect):
        command.add_argument("--output", type=Path, help="New output file (never overwrites)")
    args = parser.parse_args(argv)
    try:
        if args.command == "web":
            try:
                from .web import run_web
            except ImportError as exc:
                raise InputError("Install web dependencies with: python -m pip install '.[web]'") from exc
            import os
            dsn = os.getenv("SYSADMIN_DATABASE_URL") if args.postgres else None
            if args.postgres and not dsn:
                raise InputError("Set SYSADMIN_DATABASE_URL for PostgreSQL")
            run_web(args.database, args.model, port=args.port, import_csv=args.import_csv, sites=args.sites, auth_config=args.auth_config, postgres_dsn=dsn, model_manifest=args.model_manifest,categories=args.categories,ocr_lang=args.ocr_lang,grounding_model_dir=args.grounding_model_dir,grounding_device=args.grounding_device)
            return 0
        if args.command == "ad-plan":
            policy, pattern = load_policy(args.policy)
            rows = plan_ou(load_csv(args.computers, ("name", "current_ou")), policy, pattern)
            payload = csv_text(rows) if args.format == "csv" else json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        elif args.command == "inventory-diff":
            rows = inventory_diff(load_csv(args.before, INVENTORY_COLUMNS),
                                  load_csv(args.after, INVENTORY_COLUMNS))
            payload = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        elif args.command == "inventory-vision":
            inventory = load_csv(args.inventory, INVENTORY_COLUMNS)
            build_index(inventory)
            rows = []
            for photo in args.image:
                words = recognize(photo, lang=args.lang, timeout=args.timeout)
                result = match_photo(words, inventory, minimum_confidence=args.min_confidence)
                rows.append(dict(image=str(photo), **result))
            payload = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        else:
            detector = EquipmentDetector(args.model, manifest=args.model_manifest)
            inventory = load_csv(args.inventory, INVENTORY_COLUMNS) if args.inventory else None
            if inventory is not None:
                build_index(inventory)
            rows = []
            for photo in args.image:
                result = detector.detect(photo, min_confidence=args.min_confidence)
                if inventory is not None:
                    result["image_level_label_review"] = match_photo(
                        recognize(photo, lang=args.ocr_lang), inventory)
                rows.append(result)
            payload = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="") as output:
                output.write(payload)
        else:
            sys.stdout.write(payload)
        return 0
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
