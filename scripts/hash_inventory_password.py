"""Generate a local account password hash; never pass passwords on the CLI."""
import getpass
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.auth import hash_password

if __name__ == "__main__":
    password = getpass.getpass("Password (12–256 characters): ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match")
    print(hash_password(password))
