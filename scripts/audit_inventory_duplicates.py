"""Generate a private cross-split similarity report for human review."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.duplicate_audit import scan
from sysadmin_toolkit.core import InputError

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--max-comparisons",type=int,default=2_000_000)
    parser.add_argument("--max-pairs",type=int,default=5000)
    parser.add_argument("--heldout-only",action="store_true")
    args=parser.parse_args()
    try:
        if args.output.exists(): raise InputError("Choose a new report filename")
        report=scan(args.dataset,max_comparisons=args.max_comparisons,max_pairs=args.max_pairs,heldout_only=args.heldout_only)
        with args.output.open("x",encoding="utf-8") as handle:
            json.dump(report,handle,ensure_ascii=False,indent=2)
        print(json.dumps({key:report[key] for key in ("complete","comparisons","requires_review","dataset_sha256")}|{"candidate_pairs":len(report["pairs"])},indent=2))
    except (InputError,OSError,ValueError) as exc:
        parser.error(str(exc))
    if not report["complete"]: sys.exit(2)
