"""Combine independently reviewed offline packet CSV batches without approving new rows."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.review_packet import merge_approved_batches

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--heldout-only",action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(merge_approved_batches(args.inputs, args.output, heldout_only=args.heldout_only), indent=2))
    except (InputError, OSError, ValueError) as exc:
        parser.error(str(exc))
