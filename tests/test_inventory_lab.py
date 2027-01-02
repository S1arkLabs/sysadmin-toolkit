"""Synthetic local-lab bootstrap and login regression."""
import importlib.util
import os
import re
import tempfile
import unittest
from pathlib import Path

HAS_WEB = all(importlib.util.find_spec(m) for m in ("flask", "PIL", "openpyxl"))
PASSWORD = "synthetic-only-password"


@unittest.skipUnless(HAS_WEB, "optional web dependencies unavailable")
class InventoryLabTests(unittest.TestCase):
    def test_setup_login_and_no_overwrite(self):
        from scripts.run_inventory_lab import initialize
        from sysadmin_toolkit.web import create_app
        from sysadmin_toolkit.capture import load_sites
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "lab"
            initialize(directory, PASSWORD)
            auth = directory / "auth.json"
            original = auth.read_bytes()
            self.assertNotIn(PASSWORD.encode(), original)
            if os.name == "posix":
                self.assertEqual(auth.stat().st_mode & 0o777, 0o600)
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(FileExistsError):
                initialize(directory, "another-synthetic-password")
            self.assertEqual(auth.read_bytes(), original)
            sites = directory / "sites.json"
            self.assertEqual(len(load_sites(sites)), 2)
            app = create_app(directory / "inventory.sqlite3", sites=sites, auth_config=auth)
            client = app.test_client()
            self.assertEqual(client.get("/api/capture").status_code, 401)
            token = re.search(rb'name="csrf-token" content="([^"]+)"',
                              client.get("/login").data).group(1).decode()
            result = client.post("/api/login", json={"username": "demo-admin",
                                 "password": PASSWORD, "provider": "local"},
                                 headers={"X-CSRF-Token": token})
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual(client.get("/api/assets").json, [])
            self.assertEqual(client.get("/capture?lang=ru").status_code, 200)

    def test_invalid_password_does_not_create_directory(self):
        from scripts.run_inventory_lab import initialize
        from sysadmin_toolkit.core import InputError
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "lab"
            with self.assertRaises(InputError):
                initialize(directory, "short")
            self.assertFalse(directory.exists())


if __name__ == "__main__":
    unittest.main()
