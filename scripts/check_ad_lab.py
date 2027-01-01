"""Interactive read-only check against an explicitly authorized disposable AD lab."""
import argparse
import getpass
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from sysadmin_toolkit.auth import load_auth,ldap_identity,ROLES
from sysadmin_toolkit.core import InputError


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auth-config",type=Path,required=True)
    parser.add_argument("--confirm-isolated-lab",action="store_true",
                        help="Confirm this is a disposable lab, not a production directory")
    expected=parser.add_mutually_exclusive_group(required=True)
    expected.add_argument("--expect-role",action="append",choices=sorted(ROLES))
    expected.add_argument("--expect-denied",action="store_true")
    args=parser.parse_args()
    if not args.confirm_isolated_lab:
        parser.error("Use an explicitly authorized isolated directory only")
    try:
        config=load_auth(args.auth_config)["ldap"]
        if not config: raise InputError("LDAPS configuration missing")
    except (InputError,OSError):
        print("FAIL: invalid private LDAPS configuration",file=sys.stderr)
        return 2
    username=input("Synthetic lab account: ").strip()
    password=getpass.getpass("Lab password: ")
    try:
        identity=ldap_identity(config,username,password)
    except ImportError:
        print("FAIL: install the optional auth dependencies",file=sys.stderr)
        return 2
    finally:
        del password
    if args.expect_denied:
        ok=identity is None
    else:
        ok=identity is not None and set(identity["roles"])==set(args.expect_role)
    print("PASS: expected directory access result" if ok else "FAIL: directory access or role mismatch")
    return 0 if ok else 1


if __name__=="__main__":
    raise SystemExit(main())
