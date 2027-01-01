import importlib.util
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HAS_WEB = all(importlib.util.find_spec(m) for m in ("flask", "PIL", "openpyxl"))
HAS_DETECTION = all(importlib.util.find_spec(m) for m in ("onnxruntime", "numpy", "PIL"))


def record(**kwargs):
    return dict(asset_id="PC-001", kind="computer", name="Reception", location="HQ",
                address="192.0.2.10", serial_number="DEMO1234", manufacturer="", model="", description="", mac_addresses="", **kwargs)


@unittest.skipUnless(HAS_WEB, "optional web dependencies unavailable")
class WebTests(unittest.TestCase):
    def setUp(self):
        from sysadmin_toolkit.web import create_app
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "inventory.sqlite3"
        self.app = create_app(self.db)
        self.app.testing = True
        self.client = self.app.test_client()
        self.page = self.client.get("/")
        self.token = re.search(rb'name="csrf-token" content="([^"]+)"', self.page.data).group(1).decode()
        self.headers = {"X-CSRF-Token": self.token}

    def tearDown(self):
        self.temp.cleanup()

    def add(self, data=None):
        return self.client.post("/api/assets", json=data or record(), headers=self.headers)

    def test_dashboard_and_static(self):
        self.assertEqual(self.page.status_code, 200)
        self.assertIn(b"Equipment inventory", self.page.data)
        self.assertIn("frame-ancestors 'none'", self.page.headers["Content-Security-Policy"])
        with self.client.get("/static/inventory.js") as response:
            self.assertEqual(response.status_code, 200)

    def test_dashboard_honors_configured_ocr_language(self):
        from sysadmin_toolkit.web import create_app
        for lang in ("eng", "eng+rus", "rus"):
            with self.subTest(lang=lang):
                page=create_app(self.db,ocr_lang=lang).test_client().get("/")
                self.assertRegex(page.data,rb'<option value="'+re.escape(lang.encode())+rb'"\s+selected>')

    def test_reject_external_host(self):
        self.assertEqual(self.client.get("/", headers={"Host": "example.test"}).status_code, 400)

    def test_csrf_required(self):
        self.assertEqual(self.client.post("/api/assets", json=record()).status_code, 403)

    def test_create_and_list(self):
        self.assertEqual(self.add().status_code, 201)
        self.assertEqual(self.client.get("/api/assets").json, [{**record(),**{"property_category":"","quantity":"1","usage":"","condition":"","site_id":""}}])

    def test_duplicate_case_insensitive(self):
        self.add()
        altered = dict(record(), asset_id="pc-001")
        self.assertEqual(self.add(altered).status_code, 400)
        self.assertEqual(len(self.client.get("/api/assets").json), 1)

    def test_edit(self):
        self.add()
        altered = dict(record(), location="Branch")
        result = self.client.put("/api/assets/PC-001", json=altered, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.get("/api/assets").json[0]["location"], "Branch")

    def test_id_immutable(self):
        self.add()
        result = self.client.put("/api/assets/PC-001", json=dict(record(), asset_id="PC-999"), headers=self.headers)
        self.assertEqual(result.status_code, 400)

    def test_persistent_database(self):
        from sysadmin_toolkit.web import create_app
        self.add()
        new = create_app(self.db).test_client()
        self.assertEqual(new.get("/api/assets").json, [{**record(),**{"property_category":"","quantity":"1","usage":"","condition":"","site_id":""}}])

    def test_invalid_type(self):
        self.assertEqual(self.add(dict(record(), kind="unknown")).status_code, 400)

    def test_excel_export_literal_string(self):
        from openpyxl import load_workbook
        self.add(dict(record(),name="=1+1"))
        self.add(dict(record(),asset_id="PC-002"))
        response = self.client.get("/api/export.xlsx")
        self.assertEqual(response.status_code, 200)
        sheet=load_workbook(io.BytesIO(response.data)).active
        self.assertEqual(sheet.max_row,3)
        self.assertEqual(sheet["A2"].value,"PC-001")
        self.assertEqual(sheet["C2"].value,"=1+1")
        self.assertEqual(sheet["C2"].data_type,"s")
        self.assertEqual(sheet["A3"].value,"PC-002")

    def test_csv_export_escaped(self):
        self.add(dict(record(),name="=1+1"))
        response = self.client.get("/api/export.csv")
        self.assertIn(b"'=1+1",response.data)

    def test_import_only_empty(self):
        from sysadmin_toolkit.web import Registry
        registry=Registry(self.db)
        registry.seed(ROOT/"examples"/"vision-inventory.csv")
        self.assertEqual(len(registry.list()),2)
        with self.assertRaises(ValueError):
            registry.seed(ROOT/"examples"/"vision-inventory.csv")

    def test_upload_invalid_image(self):
        with patch("sysadmin_toolkit.web.shutil.which", return_value="/usr/bin/tesseract"):
            from sysadmin_toolkit.web import create_app
            client=create_app(self.db).test_client()
            token=re.search(rb'name="csrf-token" content="([^"]+)"', client.get("/").data).group(1).decode()
            result=client.post("/api/analyze", data={"image":(io.BytesIO(b"bad"),"x.png"),"ocr":"true"},
                               headers={"X-CSRF-Token":token})
        self.assertEqual(result.status_code,400)

    def test_detection_unconfigured(self):
        result=self.client.post("/api/analyze",data={"image":(io.BytesIO(b"fake"),"x.png"),"detection":"true"},headers=self.headers)
        self.assertEqual(result.status_code,400)
        self.assertIn("not configured",result.json["error"])

    @unittest.skipUnless(os.getenv("SYSADMIN_YOLOX_MODEL") and HAS_DETECTION, "optional verified detector not configured")
    def test_real_detector_web_upload(self):
        from sysadmin_toolkit.web import create_app
        client=create_app(self.db,os.environ["SYSADMIN_YOLOX_MODEL"]).test_client()
        token=re.search(rb'name="csrf-token" content="([^"]+)"',client.get("/").data).group(1).decode()
        with (ROOT/"examples"/"workspace-cc0.jpg").open("rb") as photo:
            result=client.post("/api/analyze",data={"image":(photo,"demo.jpg"),"detection":"true"},headers={"X-CSRF-Token":token})
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json["detection"]["counts"],{"keyboard":1,"mouse":1})
        self.assertNotIn("image",result.json["detection"])
        self.assertEqual(client.get("/api/assets").json,[])

    @unittest.skipUnless(__import__("shutil").which("tesseract"),"optional OCR unavailable")
    def test_real_ocr_web_upload(self):
        from sysadmin_toolkit.web import Registry
        Registry(self.db).seed(ROOT/"examples"/"vision-inventory.csv")
        with (ROOT/"examples"/"synthetic-label.png").open("rb") as photo:
            result=self.client.post("/api/analyze",data={"image":(photo,"label.png"),"ocr":"true"},headers=self.headers)
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json["ocr"]["candidate_asset_ids"],["PRN-001"])
        self.assertEqual(len(self.client.get("/api/assets").json),2)


if __name__=="__main__":
    unittest.main()
