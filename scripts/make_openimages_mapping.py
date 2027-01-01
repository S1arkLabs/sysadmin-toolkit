"""Resolve exact inventory class names against the downloaded boxable class CSV."""
import argparse
import csv
import json
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.core import InputError

# Explicit semantics; never map television to monitor or generic electronics to servers.
NAMES = {
    "chair": "Chair",
    "desk": "Desk",
    "laptop": "Laptop",
    "monitor": "Computer monitor",
    "keyboard": "Computer keyboard",
    "mouse": "Computer mouse",
}


def resolve_mapping(path, classes):
    if not classes or len(set(classes)) != len(classes) or any(c not in NAMES for c in classes):
        raise InputError("Choose distinct supported exact class mappings")
    descriptions = {}
    seen_ids = set()
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        for i, row in enumerate(csv.reader(stream)):
            if i == 0 and row == ["LabelName", "DisplayName"]:
                continue
            if len(row) != 2 or not re.fullmatch(r"/(?:m|g)/[A-Za-z0-9_]+", row[0]) or row[0] in seen_ids:
                raise InputError("Invalid or duplicate boxable class entry")
            mid, name = row
            seen_ids.add(mid)
            descriptions.setdefault(name, []).append(mid)
    mapping = {}
    for kind in sorted(classes):
        matches = descriptions.get(NAMES[kind], [])
        if len(matches) != 1:
            raise InputError(f"Exact class missing or ambiguous: {NAMES[kind]}")
        mapping[matches[0]] = kind
    return mapping


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classes-csv", required=True, type=Path)
    parser.add_argument("--classes", required=True, nargs="+", choices=sorted(NAMES))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        mapping = resolve_mapping(args.classes_csv, args.classes)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(mapping, file, indent=2)
        print(json.dumps(mapping, indent=2))
    except (InputError, OSError, ValueError) as exc:
        parser.error(str(exc))
