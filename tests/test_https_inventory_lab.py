"""Portable HTTPS lab bootstrap checks; Compose runs separately in CI."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.https_inventory_lab import (
    compose_command, compose_environment, prepare, read_settings, settings,
)
from sysadmin_toolkit.core import InputError

PROJECT = "s1ark-lab-0123456789ab"


class HttpsLabTests(unittest.TestCase):
    def test_explicit_safe_network(self):
        for host, bind, port in [
            ("inventory.test", "0.0.0.0", 18443),
            ("inventory.test", "8.8.8.8", 18443),
            ("inventory.test", "192.168.1.1", 443),
            ("inventory.example.com", "127.0.0.1", 18443),
            ("bad..test", "127.0.0.1", 18443),
            ("inventory.test", 2130706433, 18443),
            ("192.168.1.3", "192.168.1.2", 18443),
            ("8.8.8.8", "192.168.1.2", 18443),
        ]:
            with self.subTest(host=host, bind=bind, port=port):
                with self.assertRaises(InputError):
                    settings(host, bind, port, "eng", PROJECT)
        self.assertEqual(settings("inventory.test", "192.168.1.2", 18443,
                                  "eng+rus", PROJECT)["bind"], "192.168.1.2")

    def test_ip_host_matches_bind(self):
        for address in ("127.0.0.1", "192.168.1.2", "10.1.2.3"):
            with self.subTest(address=address):
                config = settings(address, address, 18443, "eng", PROJECT)
                self.assertEqual(config["host"], config["bind"])

    def test_overrides_ambient_deployment_settings(self):
        config = settings("inventory.test", "127.0.0.1", 18443, "eng", PROJECT)
        with patch.dict(os.environ, {"INVENTORY_BIND": "0.0.0.0",
                                     "INVENTORY_MODEL": "/other/model",
                                     "COMPOSE_PROJECT_NAME": "unrelated"}):
            env = compose_environment(config)
        self.assertEqual(env["INVENTORY_BIND"], "127.0.0.1")
        self.assertEqual(env["INVENTORY_MODEL"], "")
        self.assertNotIn("COMPOSE_PROJECT_NAME", env)
        command = compose_command(Path("/test/lab"), config)
        self.assertEqual(command[:4], ["docker", "compose", "-p", PROJECT])

    def test_invalid_input_leaves_no_directory(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "lab"
            with self.assertRaises(InputError):
                prepare(directory, "synthetic-only-password", bind="0.0.0.0")
            self.assertFalse(directory.exists())
            with self.assertRaises(InputError):
                prepare(directory, "short")
            self.assertFalse(directory.exists())

    @unittest.skipUnless(importlib.util.find_spec("flask"), "optional web dependency unavailable")
    def test_prepare_preserves_secrets_and_uses_fictional_sites(self):
        from sysadmin_toolkit.auth import load_auth, check_password
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "lab"
            config = prepare(directory, "synthetic-only-password")
            self.assertEqual(read_settings(directory), config)
            self.assertTrue((directory / "deploy/compose.yaml").is_file())
            self.assertFalse((directory / ".git").exists())
            auth = load_auth(directory / "private/config/auth.json")
            self.assertTrue(check_password("synthetic-only-password",
                                           auth["local_users"]["demo-admin"]["password_hash"]))
            secrets = directory / "private/secrets"
            values = [p.read_text() for p in secrets.iterdir()]
            self.assertEqual(len(values), 3)
            self.assertEqual(len(set(values)), 3)
            self.assertTrue(all(len(v) >= 32 for v in values))
            if os.name == "posix":
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(FileExistsError):
                prepare(directory, "another-synthetic-password")
            self.assertEqual([p.read_text() for p in secrets.iterdir()], values)


if __name__ == "__main__":
    unittest.main()
