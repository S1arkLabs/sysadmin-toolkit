"""Shortlist Open Images IDs for manual license, privacy and annotation review."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.openimages import shortlist
from sysadmin_toolkit.core import InputError

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--mapping",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--per-class",type=int,default=100)
    parser.add_argument("--splits",nargs="+",choices=("train","val","test"),default=("train","val","test"))
    parser.add_argument("--seed",default="s1arklabs-v1")
    args=parser.parse_args()
    try:
        print(json.dumps(shortlist(args.source,args.mapping,args.output,per_class=args.per_class,seed=args.seed,splits=args.splits),indent=2))
    except (InputError,OSError,ValueError) as exc:
        parser.error(str(exc))
