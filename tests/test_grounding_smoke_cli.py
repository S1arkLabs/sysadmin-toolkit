import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import smoke_grounding_web as runner
from sysadmin_toolkit.core import InputError


class GroundingSmokeCLITests(unittest.TestCase):
    def test_write_once(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["smoke", "--model-dir", temp, "--output", str(path)]
            with patch("sys.argv", args), patch.object(runner, "smoke", return_value={"smoke_passed": True}) as fake:
                self.assertEqual(runner.main(), 0)
                self.assertEqual(json.loads(path.read_text()), {"smoke_passed": True})
                with self.assertRaises(SystemExit):
                    runner.main()
                fake.assert_called_once()

    def test_failed_run_does_not_create_success_report(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            with patch("sys.argv", ["smoke", "--model-dir", temp, "--output", str(path)]), patch.object(
                runner, "smoke", side_effect=InputError("test failure")
            ):
                self.assertEqual(runner.main(), 1)
                self.assertFalse(path.exists())
