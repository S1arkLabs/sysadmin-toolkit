"""Build a private offline review packet from downloaded, unapproved candidates."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.review_packet import make_packet

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--shortlist", required=True, type=Path)
    parser.add_argument("--mapping", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    try:
        print(json.dumps(make_packet(args.source, args.shortlist, args.mapping, args.output,
                                     offset=args.offset, limit=args.limit), indent=2))
    except (InputError, OSError, ValueError) as exc:
        parser.error(str(exc))
