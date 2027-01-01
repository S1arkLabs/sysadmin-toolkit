"""Synthetic fixture and production-inference isolation checks."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from sysadmin_toolkit.model_manifest import create_manifest, verify_custom_model

HAS_PIL = bool(importlib.util.find_spec("PIL"))


class SmokeTests(unittest.TestCase):
    @unittest.skipUnless(HAS_PIL, "Pillow unavailable")
    def test_generated_fixture_is_deterministic_and_screened(self):
        from training.make_smoke_dataset import generate
        from sysadmin_toolkit.duplicate_audit import scan
        with tempfile.TemporaryDirectory() as temp:
            a = Path(temp) / "a"
            b = Path(temp) / "b"
            first, second = generate(a), generate(b)
            self.assertEqual(first, second)
            self.assertTrue(first["synthetic"])
            self.assertEqual(first["classes"], ["monitor", "chair"])
            self.assertEqual(first["counts"]["train"]["images"], 24)
            self.assertEqual(first["counts"]["test"]["images"], 8)
            self.assertFalse(scan(a)["requires_review"])
            with self.assertRaises(FileExistsError):
                generate(a)

    def test_checkpoint_selection(self):
        from training.kaggle_train import select_checkpoint
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with self.assertRaises(RuntimeError):
                select_checkpoint(directory, synthetic_smoke=True)
            last = directory / "last_epoch_ckpt.pth"
            last.touch()
            self.assertEqual(select_checkpoint(directory, synthetic_smoke=True), last)
            with self.assertRaisesRegex(RuntimeError, "validation-selected"):
                select_checkpoint(directory, synthetic_smoke=False)
            best = directory / "best_ckpt.pth"
            best.touch()
            self.assertEqual(select_checkpoint(directory, synthetic_smoke=True), best)
            self.assertEqual(select_checkpoint(directory, synthetic_smoke=False), best)

    def test_smoke_manifest_rejected_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            model = Path(temp) / "test.onnx"
            model.write_bytes(b"synthetic model fixture")
            manifest = model.with_suffix(".json")
            data = create_manifest(model, "synthetic-smoke", ["monitor"], dataset_sha256="a"*64)
            data["synthetic_smoke"] = True
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "not approved for deployment"):
                verify_custom_model(model, manifest)
            self.assertEqual(verify_custom_model(model, manifest, allow_synthetic_smoke=True)[1], data)
            data["synthetic_smoke"] = "false"
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "not approved for deployment"):
                verify_custom_model(model, manifest, allow_synthetic_smoke=True)


if __name__ == "__main__":
    unittest.main()
