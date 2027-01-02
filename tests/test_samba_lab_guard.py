"""Safety regression for the CI-only Samba provisioner."""
import os
import unittest
from unittest.mock import patch

from scripts.check_samba_ad import validate_isolation


class SambaLabGuardTests(unittest.TestCase):
    def test_explicit_opt_in_is_required(self):
        with patch.dict(os.environ, {"S1ARK_ISOLATED_SAMBA": "0"}):
            with self.assertRaises(RuntimeError):
                validate_isolation()

    def test_container_marker_is_required(self):
        with patch.dict(os.environ, {"S1ARK_ISOLATED_SAMBA": "1"}), \
                patch("scripts.check_samba_ad.Path.exists", return_value=False):
            with self.assertRaises(RuntimeError):
                validate_isolation()

    def test_nonloopback_interface_is_rejected(self):
        from pathlib import Path
        with patch.dict(os.environ, {"S1ARK_ISOLATED_SAMBA": "1"}), \
                patch("scripts.check_samba_ad.Path.exists", return_value=True), \
                patch("scripts.check_samba_ad.Path.iterdir",
                      return_value=[Path("lo"), Path("eth0")]):
            with self.assertRaises(RuntimeError):
                validate_isolation()

    def test_loopback_container_is_accepted(self):
        from pathlib import Path
        with patch.dict(os.environ, {"S1ARK_ISOLATED_SAMBA": "1"}), \
                patch("scripts.check_samba_ad.Path.exists", return_value=True), \
                patch("scripts.check_samba_ad.Path.iterdir", return_value=[Path("lo")]):
            validate_isolation()
