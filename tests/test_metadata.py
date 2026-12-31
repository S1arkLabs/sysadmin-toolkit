import importlib.util
import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from sysadmin_toolkit.vision import Word, extract_label_fields

ROOT=Path(__file__).resolve().parents[1]
HAS_WEB=all(importlib.util.find_spec(m) for m in ("flask","PIL","openpyxl"))


class LabelMetadataTests(unittest.TestCase):
    def test_explicit_metadata_only(self):
        lines=["Manufacturer: Example Corp","Model: Demo-42","MFG Date: 2020-04","Input: 230 V","Inventory ID: IT-001","2028 random text","Power: 95 W"]
        words=[]
        for i,line in enumerate(lines):
            words.extend(Word(w,50 if i==6 else 95,(1,1,1,1),(1,1,1,i)) for w in line.split())
        result=extract_label_fields(words)
        self.assertEqual(result["manufacturer"],"Example Corp")
        self.assertEqual(result["model"],"Demo-42")
        self.assertEqual(result["asset_id"],"IT-001")
        self.assertEqual(result["description"],"MFG Date: 2020-04\nInput: 230 V")
    def test_conflicting_model_not_prefilled(self):
        words=[Word(t,99,(1,1,1,1),(1,1,1,i)) for i,line in enumerate(["Model: A","Model: B"]) for t in line.split()]
        self.assertEqual(extract_label_fields(words)["model"],"")


@unittest.skipUnless(HAS_WEB,"web dependencies unavailable")
class MetadataStorageTests(unittest.TestCase):
    def test_old_schema_migrates_and_keeps_old_data(self):
        from sysadmin_toolkit.web import Registry
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.sqlite"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE assets(asset_id TEXT PRIMARY KEY,kind TEXT NOT NULL,name TEXT NOT NULL,location TEXT NOT NULL,address TEXT NOT NULL,serial_number TEXT NOT NULL)")
                conn.execute("INSERT INTO assets VALUES ('OLD-01','computer','Old PC','Demo','','')")
            registry=Registry(db)
            self.assertEqual(registry.list()[0]["description"],"")
            self.assertEqual(registry.list()[0]["name"],"Old PC")
    def test_capture_metadata_and_resurvey_preservation(self):
        from sysadmin_toolkit.web import create_app
        with tempfile.TemporaryDirectory() as tmp:
            client=create_app(Path(tmp)/"test.sqlite").test_client()
            token=re.search(rb'name="csrf-token" content="([^"]+)"',client.get("/capture").data).group(1).decode()
            def save(**kwargs):
                fields=dict(asset_id="M-01",name="Printer",kind="printer",site_id="demo",
                            overview=(io.BytesIO((ROOT/"examples/workspace-cc0.jpg").read_bytes()),"a.jpg"),
                            label=(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"b.png"))
                fields.update(kwargs)
                return client.post("/api/capture",data=fields,headers={"X-CSRF-Token":token})
            self.assertEqual(save(manufacturer="Example",model="M42",description="MFG: 2020\nInput: 230 V").status_code,201)
            registry=client.get("/api/assets").json[0]
            self.assertEqual(registry["description"],"MFG: 2020\nInput: 230 V")
            self.assertEqual(client.get("/api/capture").json[0]["manufacturer"],"Example")
            self.assertEqual(save(confirm_existing="true").status_code,201)
            self.assertEqual(client.get("/api/assets").json[0]["model"],"M42")
            self.assertEqual(client.get("/api/export.xlsx").status_code,200)
            pending=save(asset_id="",name="",description="Unclear label")
            self.assertEqual(pending.json["status"],"pending")
            self.assertEqual(len(client.get("/api/assets").json),1)
            key=pending.json["id"]
            self.assertEqual(client.get(f"/api/capture/{key}/label").status_code,200)
            response=client.post(f"/api/capture/{key}/resolve",json={"asset_id":"M-02","name":"Chair","kind":"chair"},
                                 headers={"X-CSRF-Token":token})
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual(len(client.get("/api/assets").json),2)
            duplicate=save(defer_duplicates="true")
            self.assertEqual(duplicate.json["status"],"pending")
            key=duplicate.json["id"]
            self.assertEqual(client.post(f"/api/capture/{key}/resolve",json={"asset_id":"M-01","name":"Printer"},headers={"X-CSRF-Token":token}).status_code,409)
            self.assertEqual(client.post(f"/api/capture/{key}/resolve",json={"asset_id":"M-01","name":"Printer","confirm_existing":True},headers={"X-CSRF-Token":token}).status_code,200)
            self.assertEqual(len(client.get("/api/assets").json),2)
