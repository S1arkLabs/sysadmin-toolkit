"""Audit licensed COCO inventory images and prevent split leakage."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.dataset import validate_dataset

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset",type=Path)
    parser.add_argument("--heldout-only",action="store_true")
    args=parser.parse_args()
    print(json.dumps(validate_dataset(args.dataset, heldout_only=args.heldout_only),indent=2))
