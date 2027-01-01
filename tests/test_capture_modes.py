"""Contract tests for capture modes, independent state and frozen campaign reports."""
import importlib.util
import io
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
HAS_WEB=all(importlib.util.find_spec(m) for m in ("flask","PIL","openpyxl"))


@unittest.skipUnless(HAS_WEB,"web dependencies unavailable")
class CaptureModesTests(unittest.TestCase):
    def setUp(self):
        from sysadmin_toolkit.web import create_app
        self.temp=tempfile.TemporaryDirectory()
        self.app=create_app(Path(self.temp.name)/"db.sqlite")
        self.client=self.app.test_client()
        self.headers={"X-CSRF-Token":re.search(rb'name="csrf-token" content="([^"]+)"',self.client.get("/capture").data).group(1).decode()}
        self.label=(ROOT/"examples/synthetic-label.png").read_bytes()
        self.overview=(ROOT/"examples/workspace-cc0.jpg").read_bytes()
    def tearDown(self):
        self.temp.cleanup()
    def post(self,path,data):
        return self.client.post(path,json=data,headers=self.headers)
    def queue(self,mode,**kw):
        data={"capture_mode":mode,"site_id":"demo","label":(io.BytesIO(self.label),"label.png")}
        if mode!="it":data["overview"]=(io.BytesIO(self.overview),"overview.jpg")
        data.update(kw)
        return self.client.post("/api/capture/queue",data=data,headers=self.headers)
    def review(self,key,**kw):
        return self.post(f"/api/capture/{key}/resolve",{"asset_id":"TEST-001","name":"Example",**kw})

    def test_local_category_config(self):
        import json
        from sysadmin_toolkit.web import create_app
        cfg=Path(self.temp.name)/"categories.json"
        cfg.write_text(json.dumps({"special":"Special property"}))
        self.app=create_app(Path(self.temp.name)/"db.sqlite",categories=cfg)
        self.client=self.app.test_client()
        self.headers={"X-CSRF-Token":re.search(rb'name="csrf-token" content="([^"]+)"',self.client.get("/capture").data).group(1).decode()}
        self.assertEqual(self.queue("ordinary",property_category="bad").status_code,400)
        r=self.queue("ordinary",property_category="special")
        self.assertEqual(r.status_code,201,r.json)
        self.app.extensions["inventory_job_tick"]()
        self.assertEqual(self.review(r.json["id"]).status_code,200)
        self.assertEqual(self.client.get("/api/assets").json[0]["property_category"],"special")

    def test_it_only_label_and_independent_state(self):
        resp=self.queue("it")
        self.assertEqual(resp.status_code,201,resp.json)
        key=resp.json["id"]
        self.assertEqual(self.client.get(f"/api/capture/{key}/overview").status_code,404)
        self.assertEqual(self.client.get(f"/api/capture/{key}/label").data,self.label)
        self.assertTrue(self.app.extensions["inventory_job_tick"]())
        self.assertEqual(self.review(key).status_code,400)
        self.assertEqual(self.post(f"/api/capture/{key}/state",{"usage":"unused","condition":"working"}).status_code,200)
        self.assertEqual(self.review(key,mac_addresses="020000000001;02-00-00-00-00-02").status_code,200)
        row=self.client.get("/api/assets").json[0]
        self.assertEqual(row["mac_addresses"],"02:00:00:00:00:01; 02:00:00:00:00:02")
        self.assertEqual(self.client.get("/api/capture").json[0]["mac_addresses"],row["mac_addresses"])
        self.assertEqual((row["property_category"],row["usage"],row["condition"],row["quantity"]),("it","unused","working","1"))
        self.assertEqual(self.post(f"/api/capture/{key}/state",{"usage":"used","condition":"broken"}).status_code,409)

    def test_ru_capture(self):
        page=self.client.get("/capture?lang=ru").data.decode()
        self.assertIn('lang="ru"',page)
        self.assertIn("ИТ-оборудование",page)
        self.assertIn("Не используется",page)
        self.assertIn("Синхронизировать",page)
        self.assertIn('lang="en"',self.client.get("/capture?lang=en").data.decode())

    def test_validated_room_qr(self):
        r=self.post("/api/capture/room-qr",{"code":"S1ARKROOM:v1:demo:demo-room"})
        self.assertEqual(r.json,{"site_id":"demo","room":"Demo room"})
        for value in ("https://example.test/room","S1ARKROOM:v1:demo:missing","S1ARKROOM:v1:other:demo-room"):
            self.assertEqual(self.post("/api/capture/room-qr",{"code":value}).status_code,400)

    @unittest.skipUnless(importlib.util.find_spec("zxingcpp"),"optional QR decoder unavailable")
    def test_room_qr_photo(self):
        import zxingcpp
        from PIL import Image
        for code,status in (("S1ARKROOM:v1:demo:demo-room",200),("https://example.test/room",400)):
            barcode=zxingcpp.create_barcode(code,zxingcpp.BarcodeFormat.QRCode)
            raw=zxingcpp.write_barcode_to_image(barcode,scale=5)
            image=Image.frombytes("L",(memoryview(raw).shape[1],memoryview(raw).shape[0]),bytes(raw))
            f=io.BytesIO();image.save(f,"PNG");f.seek(0)
            r=self.client.post("/api/capture/room-qr",data={"photo":(f,"room.png")},headers=self.headers)
            self.assertEqual(r.status_code,status,r.json)

    def test_outbox_repair_closed_campaign(self):
        day=datetime.now(timezone.utc).date().isoformat()
        r=self.post("/api/campaigns",{"name":"Closed before sync","site_id":"demo","starts_on":day,"ends_on":day})
        campaign=r.json["id"]
        self.assertEqual(self.post(f"/api/campaigns/{campaign}/close",{}).status_code,200)
        params={"client_key":"f"*32,"client_operator":"local-demo"}
        blocked=self.queue("ordinary",campaign_id=campaign,**params)
        self.assertEqual(blocked.status_code,400)
        self.assertEqual(blocked.json["code"],"campaign_unavailable")
        receipt="/api/capture/outbox/"+params["client_key"]
        self.assertFalse(self.client.get(receipt).json["received"])
        moved=self.queue("ordinary",**params)
        self.assertEqual(moved.status_code,201,moved.json)
        self.assertEqual(self.client.get(receipt).json["id"],moved.json["id"])
        self.assertEqual(self.queue("ordinary",**params).json["id"],moved.json["id"])
        self.assertEqual(self.queue("ordinary",campaign_id=campaign,**params).json["code"],"capture_key_conflict")
        self.assertEqual(len(self.client.get("/api/capture").json),1)

    def test_durable_queue_idempotency(self):
        params={"client_key":"a"*32,"client_operator":"local-demo"}
        first=self.queue("it",**params)
        self.assertEqual(first.status_code,201,first.json)
        second=self.queue("it",**params)
        self.assertEqual(second.status_code,200,second.json)
        self.assertEqual(first.json["id"],second.json["id"])
        self.assertEqual(self.queue("it",room="different",**params).status_code,409)
        self.assertEqual(self.queue("it",client_key="b"*32,client_operator="different").status_code,403)
        self.assertEqual(self.queue("it",client_key="invalid",client_operator="local-demo").status_code,400)
        self.assertEqual(len(self.client.get("/api/capture").json),1)
        key=first.json["id"]
        state={"usage":"used","condition":"working","client_operator":"local-demo"}
        self.assertEqual(self.post(f"/api/capture/{key}/state",state).status_code,200)
        self.app.extensions["inventory_job_tick"]()
        self.assertEqual(self.review(key).status_code,200)
        self.assertEqual(self.post(f"/api/capture/{key}/state",state).status_code,200)
        self.assertEqual(self.queue("it",**params).json["status"],"confirmed")

    def test_bulk_requires_explicit_group_and_quantity(self):
        self.assertEqual(self.queue("bulk",quantity="20").status_code,400)
        self.assertEqual(self.queue("bulk",quantity="1",confirm_group="true").status_code,400)
        r=self.queue("bulk",quantity="20",confirm_group="true")
        self.assertEqual(r.status_code,201,r.json)
        key=r.json["id"]
        self.app.extensions["inventory_job_tick"]()
        self.assertEqual(self.review(key).status_code,400)
        self.assertEqual(self.review(key,confirm_group=True).status_code,200)
        self.assertEqual(self.client.get("/api/assets").json[0]["quantity"],"20")

    def test_optional_extra_and_no_label(self):
        from PIL import Image
        f=io.BytesIO();Image.new("RGB",(30,40),"red").save(f,"PNG");f.seek(0)
        r=self.queue("ordinary",label=None,no_label="true",extra=(f,"extra.png"))
        self.assertEqual(r.status_code,201,r.json)
        key=r.json["id"]
        self.assertEqual(self.client.get(f"/api/capture/{key}/label").status_code,404)
        self.assertEqual(self.client.get(f"/api/capture/{key}/extra").status_code,200)
        self.app.extensions["inventory_job_tick"]()
        self.assertEqual(self.review(key,asset_id="",unlabeled=True).status_code,200)
        self.assertTrue(self.client.get("/api/assets").json[0]["asset_id"].startswith("TEMP-"))

    def test_campaign_baseline_and_frozen_report(self):
        day=datetime.now(timezone.utc).date().isoformat()
        self.assertEqual(self.post("/api/assets",{"asset_id":"OLD","kind":"chair","name":"Old chair","site_id":"demo","quantity":"2"}).status_code,201)
        r=self.post("/api/campaigns",{"name":"=Annual test","site_id":"demo","starts_on":day,"ends_on":day})
        self.assertEqual(r.status_code,201,r.json)
        campaign=r.json["id"]
        params={"client_key":"c"*32,"client_operator":"local-demo"}
        item=self.queue("ordinary",campaign_id=campaign,**params).json["id"]
        self.assertEqual(self.client.get(f"/api/campaigns/{campaign}/export.xlsx").status_code,409)
        self.assertEqual(self.post(f"/api/campaigns/{campaign}/close",{}).status_code,409)
        self.app.extensions["inventory_job_tick"]()
        self.assertEqual(self.review(item,asset_id="OLD",confirm_existing=True).status_code,200)
        result=self.post(f"/api/campaigns/{campaign}/close",{})
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json["report"]["found"],1)
        self.assertEqual(result.json["report"]["quantity_mismatches"][0]["expected"],"2")
        before=self.client.get(f"/api/campaigns/{campaign}").json
        self.assertEqual(self.queue("ordinary",campaign_id=campaign).status_code,400)
        self.assertEqual(self.queue("ordinary",campaign_id=campaign,**params).json["id"],item)
        from openpyxl import load_workbook
        export=self.client.get(f"/api/campaigns/{campaign}/export.xlsx")
        self.assertEqual(export.status_code,200)
        wb=load_workbook(io.BytesIO(export.data))
        self.assertEqual(wb["Observations"]["A2"].value,"OLD")
        self.assertEqual(wb["Quantity mismatches"]["B2"].value,"2")
        self.assertEqual(wb["Summary"]["B2"].data_type,"s")
        self.assertEqual(wb["Summary"]["B1"].value,"=Annual test")
        self.assertEqual(wb["Summary"]["B1"].data_type,"s")
        self.assertEqual(self.client.put("/api/assets/OLD",json={"asset_id":"OLD","kind":"chair","name":"Edited"},headers=self.headers).status_code,200)
        self.assertEqual(self.client.get(f"/api/campaigns/{campaign}").json,before)
