import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

HAS_WEB = all(importlib.util.find_spec(m) for m in ("flask", "PIL", "openpyxl"))
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(HAS_WEB, "optional web dependencies unavailable")
class CaptureTests(unittest.TestCase):
    def setUp(self):
        from sysadmin_toolkit.web import create_app
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "registry.sqlite3"
        self.sites = ROOT / "examples" / "sites.json"
        self.client = create_app(self.db, sites=self.sites).test_client()
        self.token = re.search(rb'name="csrf-token" content="([^"]+)"', self.client.get("/capture").data).group(1).decode()
        self.headers = {"X-CSRF-Token": self.token}
        self.overview = (ROOT / "examples" / "workspace-cc0.jpg").read_bytes()
        self.label = (ROOT / "examples" / "synthetic-label.png").read_bytes()

    def tearDown(self):
        self.temp.cleanup()

    def payload(self, **kwargs):
        data = dict(asset_id="PC-001", name="Desktop", kind="computer", site_id="demo-a",
                    overview=(io.BytesIO(self.overview), "device.jpg"),
                    label=(io.BytesIO(self.label), "label.png"))
        data.update(kwargs)
        return data

    def save(self, **kwargs):
        return self.client.post("/api/capture", data=self.payload(**kwargs), headers=self.headers)

    def test_mobile_page_has_camera(self):
        page = self.client.get("/capture")
        self.assertIn(b'capture="environment"', page.data)
        self.assertIn(b"Room (optional)", page.data)
        self.assertIn(b"local-demo", page.data)

    def test_geofence_confident_or_manual(self):
        for lat, lon, acc, expected in [(0.001, 0.001, 5, "demo-a"), (0.001, 0.001, 200, None), (40, 40, 2, None)]:
            result = self.client.post("/api/capture/locate", headers=self.headers,
                                      json=dict(latitude=lat, longitude=lon, accuracy=acc))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["site_id"], expected)

    def test_bad_coordinates(self):
        result = self.client.post("/api/capture/locate", headers=self.headers,
                                  json=dict(latitude="nan", longitude=0, accuracy=1))
        self.assertEqual(result.status_code, 400)

    def test_optional_room_and_photos_preserved(self):
        result = self.save(operator="forged")
        self.assertEqual(result.status_code, 201, result.json)
        row = self.client.get("/api/capture").json[0]
        self.assertEqual(row["room"], "")
        self.assertEqual(row["operator"], "local-demo")
        self.assertEqual(row["site_name"], "Demo branch A")
        self.assertIn("+00:00", row["recorded_at"])
        self.assertEqual(self.client.get("/api/assets").json[0]["location"], "Demo branch A")
        for role, expected in [("overview", self.overview), ("label", self.label)]:
            response = self.client.get(f"/api/capture/{row['id']}/{role}")
            self.assertEqual(response.data, expected)
            response.close()

    def test_gps_validated_server_side(self):
        result = self.save(source="gps", latitude="0.001", longitude="0.001", accuracy="5", room="201")
        self.assertEqual(result.status_code, 201, result.json)
        row = self.client.get("/api/capture").json[0]
        self.assertEqual(row["source"], "gps")
        self.assertNotIn("latitude", row)
        self.assertEqual(row["room"], "201")

    def test_gps_wrong_site_rejected(self):
        self.assertEqual(self.save(source="gps", site_id="demo-b", latitude="0.001",
                                   longitude="0.001", accuracy="5").status_code, 400)
        self.assertEqual(self.client.get("/api/assets").json, [])

    def test_duplicate_requires_explicit_confirmation(self):
        self.assertEqual(self.save().status_code, 201)
        self.assertEqual(self.save(site_id="demo-b").status_code, 409)
        self.assertEqual(len(self.client.get("/api/capture").json), 1)
        self.assertEqual(self.save(site_id="demo-b", confirm_existing="true").status_code, 201)
        self.assertEqual(len(self.client.get("/api/assets").json), 1)
        rows = self.client.get("/api/capture").json
        self.assertEqual({row["site_id"] for row in rows}, {"demo-a", "demo-b"})

    def test_invalid_images_and_site_are_atomic(self):
        self.assertEqual(self.save(label=(io.BytesIO(b"bad"), "label.png")).status_code, 400)
        self.assertEqual(self.save(label=(io.BytesIO(self.overview), "label.jpg")).status_code, 400)
        self.assertEqual(self.save(site_id="unknown").status_code, 400)
        self.assertEqual(self.client.get("/api/capture").json, [])
        self.assertEqual(self.client.get("/api/assets").json, [])

    def test_csrf_and_unknown_evidence(self):
        self.assertEqual(self.client.post("/api/capture", data=self.payload()).status_code, 403)
        self.assertEqual(self.client.get("/api/capture/" + "a" * 32 + "/label").status_code, 404)
        self.assertEqual(self.client.get("/api/capture/" + "a" * 32 + "/other").status_code, 404)

    def test_real_ocr_pair(self):
        import shutil
        if not shutil.which("tesseract"):
            self.skipTest("Tesseract not installed")
        result = self.client.post("/api/capture/analyze", data=self.payload(), headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertIn("DEMO123456", result.json["ocr"]["serial_candidates"])
        self.assertTrue(result.json["review_required"])
        self.assertEqual(self.client.get("/api/capture").json, [])


if __name__ == "__main__":
    unittest.main()
