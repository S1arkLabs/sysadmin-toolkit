"""Contract tests for the opt-in detector without downloading weights."""
import importlib.util
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.grounding import GroundingWebDetector, PROMPTS

ROOT = Path(__file__).resolve().parents[1]
HAS_PIL = importlib.util.find_spec("PIL") is not None
HAS_WEB = all(importlib.util.find_spec(m) for m in ("flask", "PIL", "openpyxl"))


@unittest.skipUnless(HAS_PIL, "Pillow unavailable")
class AdapterTests(unittest.TestCase):
    def test_adapter_review_contract_and_orientation(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp, patch(
            "sysadmin_toolkit.grounding.GroundingDetector"
        ) as constructor:
            image = Image.new("RGB", (30, 20))
            path = Path(temp) / "fixture.jpg"
            backend = constructor.return_value
            backend.load_image.return_value = image
            backend.detect_image.return_value = [
                {"kind": "chair", "score": .8, "box": [1, 2, 20, 18]}
            ]
            adapter = GroundingWebDetector(temp, "cuda")
            constructor.assert_called_once_with(temp, "cuda")
            result = adapter.detect(path, min_confidence=.6)
            backend.detect_image.assert_called_once_with(image, tuple(PROMPTS), .6)
            self.assertEqual(result["image_size"], {"width": 30, "height": 20})
            self.assertEqual(result["counts"], {"chair": 1})
            self.assertEqual(result["status"], "review_candidates")
            self.assertTrue(result["review_required"])
            backend.detect_image.return_value = []
            self.assertEqual(adapter.detect(path)["status"], "no_supported_objects")
            for bad in (0, float("nan"), 1.1):
                with self.assertRaises(InputError):
                    adapter.detect(path, min_confidence=bad)

    def test_shared_image_loader_exif(self):
        from PIL import Image
        from sysadmin_toolkit.grounding import GroundingDetector
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "rotated.jpg"
            image = Image.new("RGB", (30, 20))
            exif = image.getexif()
            exif[274] = 6
            image.save(path, exif=exif)
            self.assertEqual(GroundingDetector.load_image(path).size, (20, 30))


@unittest.skipUnless(HAS_WEB, "web dependencies unavailable")
class GroundingFlowTests(unittest.TestCase):
    def test_photo_queue_review_registry(self):
        from PIL import Image
        from sysadmin_toolkit.web import create_app
        with tempfile.TemporaryDirectory() as temp, patch(
            "sysadmin_toolkit.grounding.GroundingDetector"
        ) as constructor:
            backend = constructor.return_value
            backend.load_image.return_value = Image.new("RGB", (100, 100))
            backend.detect_image.return_value = [
                {"kind": "chair", "score": .91, "box": [3, 5, 90, 95]}
            ]
            app = create_app(Path(temp) / "db.sqlite", grounding_model_dir=temp)
            client = app.test_client()
            dashboard = client.get("/")
            self.assertIn(b"Grounding DINO Tiny (pilot)", dashboard.data)
            token = re.search(rb'name="csrf-token" content="([^"]+)"', dashboard.data)[1].decode()
            headers = {"X-CSRF-Token": token}
            photo = io.BytesIO()
            backend.load_image.return_value.save(photo, format="JPEG")
            jpeg = photo.getvalue()
            result = client.post("/api/analyze", headers=headers, data={
                "image": (io.BytesIO(jpeg), "overview.jpg"), "detection": "true"
            })
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual(result.json["detection"]["counts"], {"chair": 1})
            self.assertNotIn("image", result.json["detection"])
            result = client.post("/api/capture/queue", headers=headers,
                data={"site_id": "demo", "capture_mode": "ordinary", "no_label": "true",
                      "overview": (io.BytesIO(jpeg), "overview.jpg")})
            self.assertEqual(result.status_code, 201, result.json)
            key = result.json["id"]
            self.assertEqual(client.get("/api/assets").json, [])
            self.assertTrue(app.extensions["inventory_job_tick"]())
            row = client.get("/api/capture").json[0]
            self.assertEqual((row["status"], row["kind"]), ("pending", "chair"))
            self.assertEqual(client.get("/api/assets").json, [])
            result = client.post(f"/api/capture/{key}/resolve", headers=headers,
                                 json={"asset_id": "CHAIR-DEMO", "name": "Chair"})
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual(client.get("/api/assets").json[0]["kind"], "chair")
            self.assertEqual(client.get("/api/capture").json[0]["status"], "confirmed")
            # A label-only IT capture must bypass object detection entirely.
            with patch("sysadmin_toolkit.capture.analyze_label", return_value={
                "label_kind": "network", "metadata": {"manufacturer": "Demo", "model": "DEMO-1"},
                "serial_candidates": ["DEMO-SN"], "ocr_text": "Model: DEMO-1",
            }):
                result = client.post("/api/capture/queue", headers=headers, data={
                    "site_id": "demo", "capture_mode": "it", "usage": "used", "condition": "working",
                    "label": (io.BytesIO(jpeg), "label.jpg"),
                })
                self.assertEqual(result.status_code, 201, result.json)
                self.assertTrue(app.extensions["inventory_job_tick"]())
                label_row = next(r for r in client.get("/api/capture").json if r["id"] == result.json["id"])
                self.assertEqual((label_row["status"], label_row["model"], label_row["serial_number"]),
                                 ("pending", "DEMO-1", "DEMO-SN"))
            constructor.assert_called_once()
            self.assertEqual(backend.detect_image.call_count, 2)

    def test_mutually_exclusive_backend_options(self):
        from sysadmin_toolkit.web import create_app
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(InputError, "exactly one"):
                create_app(Path(temp) / "db.sqlite", model="unused", grounding_model_dir=temp)
