import importlib.util
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
HAS_WEB=all(importlib.util.find_spec(m) for m in ("flask","PIL","openpyxl"))


class DemoDetector:
    def detect(self,path,**kwargs):
        return {"detections":[{"kind":"monitor","score":.99,"box":[0,0,20,20]}]}


@unittest.skipUnless(HAS_WEB,"web dependencies unavailable")
class QueueTests(unittest.TestCase):
    def setUp(self):
        from sysadmin_toolkit.web import create_app
        self.temp=tempfile.TemporaryDirectory()
        self.db=Path(self.temp.name)/"registry.sqlite3"
        self.app=create_app(self.db,detector=DemoDetector())
        self.client=self.app.test_client()
        self.token=re.search(rb'name="csrf-token" content="([^"]+)"',self.client.get("/capture").data).group(1).decode()
        self.headers={"X-CSRF-Token":self.token}
    def tearDown(self):
        self.temp.cleanup()
    def enqueue(self):
        return self.client.post("/api/capture/queue",headers=self.headers,
            data=dict(site_id="demo",overview=(io.BytesIO((ROOT/"examples/workspace-cc0.jpg").read_bytes()),"a.jpg"),
                      label=(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"b.png")))
    def test_persistent_queue_and_confirmation(self):
        from sysadmin_toolkit.web import create_app
        result=self.enqueue();self.assertEqual(result.status_code,201,result.json)
        key=result.json["id"]
        self.assertEqual(self.client.get("/api/capture").json[0]["status"],"processing")
        self.assertEqual(self.client.get("/api/assets").json,[])
        app=create_app(self.db,detector=DemoDetector())
        self.assertTrue(app.extensions["inventory_job_tick"]())
        self.assertFalse(app.extensions["inventory_job_tick"]())
        row=self.client.get("/api/capture").json[0]
        self.assertEqual(row["status"],"pending")
        self.assertEqual(row["kind"],"monitor")
        self.assertEqual(self.client.post(f"/api/capture/{key}/resolve",headers=self.headers,
              json={"asset_id":"M-01","name":"Monitor"}).status_code,200)
        self.assertEqual(self.client.get("/api/capture").json[0]["status"],"confirmed")
    def test_failed_job_preserves_images(self):
        with patch.object(DemoDetector,"detect",side_effect=RuntimeError("test")):
            key=self.enqueue().json["id"]
            self.assertTrue(self.app.extensions["inventory_job_tick"]())
            self.assertEqual(self.client.get("/api/capture").json[0]["status"],"failed")
            self.assertEqual(self.client.get(f"/api/capture/{key}/overview").status_code,200)
        self.assertEqual(self.client.post(f"/api/capture/{key}/retry",headers=self.headers).status_code,200)
        self.assertTrue(self.app.extensions["inventory_job_tick"]())
        self.assertEqual(self.client.get("/api/capture").json[0]["status"],"pending")

    def test_multiple_candidates_are_reviewable_without_guessing(self):
        for detections, expected_kind in (
            ([{"kind":"chair"},{"kind":"desk"}], "other"),
            ([{"kind":"chair"},{"kind":"chair"}], "chair"),
        ):
            with self.subTest(detections=detections), patch.object(
                DemoDetector,"detect",return_value={"detections":detections}
            ):
                upload=self.client.post("/api/capture/queue",headers=self.headers,
                    data={"site_id":"demo","capture_mode":"ordinary","no_label":"true",
                          "overview":(io.BytesIO((ROOT/"examples/workspace-cc0.jpg").read_bytes()),"a.jpg")})
                self.assertEqual(upload.status_code,201,upload.json)
                self.assertTrue(self.app.extensions["inventory_job_tick"]())
                row=next(r for r in self.client.get("/api/capture").json if r["id"]==upload.json["id"])
                self.assertEqual((row["status"],row["kind"],row["quantity"]),("pending",expected_kind,"1"))
                self.assertTrue(row["job_error"])
                self.assertEqual(self.client.get("/api/assets").json,[])
                if expected_kind=="other":
                    self.assertEqual(row["name"],"")
                    self.assertIn("chair, desk",row["job_error"])

    def test_no_candidates_remains_failed(self):
        with patch.object(DemoDetector,"detect",return_value={"detections":[]}):
            upload=self.client.post("/api/capture/queue",headers=self.headers,
                data={"site_id":"demo","capture_mode":"ordinary","no_label":"true",
                      "overview":(io.BytesIO((ROOT/"examples/workspace-cc0.jpg").read_bytes()),"a.jpg")})
            self.assertEqual(upload.status_code,201,upload.json)
            self.assertTrue(self.app.extensions["inventory_job_tick"]())
            self.assertEqual(self.client.get("/api/capture").json[0]["status"],"failed")

    def test_password_lines_not_in_ocr_or_description(self):
        from sysadmin_toolkit.vision import Word, match_photo, extract_label_fields
        words=[Word(t,99,(0,0,10,10),(1,1,1,n)) for n,line in enumerate([
            "Model: DEMO-12","Wireless Password/PIN: EXAMPLE-ONLY","Power: 5V"
        ]) for t in line.split()]
        self.assertNotIn("EXAMPLE-ONLY",match_photo(words,[])["ocr_text"])
        self.assertEqual(extract_label_fields(words)["model"],"DEMO-12")
