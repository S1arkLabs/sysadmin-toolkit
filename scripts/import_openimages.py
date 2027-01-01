"""Convert a manually reviewed, local Open Images subset into Toolkit COCO format."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.openimages import convert
from sysadmin_toolkit.core import InputError

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--heldout-only",action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(convert(args.source,args.review,args.mapping,args.output,heldout_only=args.heldout_only),indent=2))
    except (InputError,OSError,ValueError) as exc:
        parser.error(str(exc))
