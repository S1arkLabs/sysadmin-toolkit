"""Integration test against a disposable PostgreSQL database (opt-in)."""
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DSN = os.getenv("SYSADMIN_TEST_POSTGRES_DSN")


@unittest.skipUnless(DSN, "disposable PostgreSQL test database not configured")
class PostgresTests(unittest.TestCase):
    def test_auth_capture_atomicity_and_persistence(self):
        from sysadmin_toolkit.auth import hash_password
        from sysadmin_toolkit.web import create_app
        import secrets
        name = "t" + secrets.token_hex(8)
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "auth.json"
            config.write_text(json.dumps({"local_users": {name: {
                "password_hash": hash_password("demo-password-123"), "roles": ["admin"]}}}))
            app = create_app(None, postgres_dsn=DSN, auth_config=config)
            client = app.test_client()
            def token(path):
                return {"X-CSRF-Token":re.search(rb'name="csrf-token" content="([^"]+)"',
                                               client.get(path).data).group(1).decode()}
            login = client.post("/api/login", json=dict(username=name,password="demo-password-123",provider="local"),
                                headers=token("/login"))
            self.assertEqual(login.status_code,200)
            overview = (ROOT / "examples/workspace-cc0.jpg").read_bytes()
            label = (ROOT / "examples/synthetic-label.png").read_bytes()
            def submit(**extra):
                data = dict(asset_id=name,kind="computer",name="Backend integration",site_id="demo",
                            overview=(io.BytesIO(overview),"a.jpg"),label=(io.BytesIO(label),"b.png"))
                data.update(extra)
                return client.post("/api/capture",data=data,headers=token("/capture"))
            self.assertEqual(submit(label=(io.BytesIO(b"bad"),"b.png")).status_code,400)
            response = submit()
            self.assertEqual(response.status_code,201,response.json)
            self.assertEqual(submit(asset_id=name.upper()).status_code,409)
            self.assertEqual(submit(asset_id=name.upper(),confirm_existing="true",room="A2").status_code,201)
            result=client.get("/api/capture").json
            records=[r for r in result if r["asset_id"]==name]
            self.assertEqual(len(records),2)
            self.assertEqual(records[0]["room"],"A2")
            self.assertEqual(client.get(f"/api/capture/{records[0]['id']}/label").data,label)
            self.assertEqual(client.get("/api/export.xlsx").status_code,200)
            persisted=create_app(None,postgres_dsn=DSN,auth_config=config)
            other=persisted.test_client()
            csrf=re.search(rb'name="csrf-token" content="([^"]+)"',other.get("/login").data).group(1).decode()
            self.assertEqual(other.post("/api/login",json=dict(username=name,password="demo-password-123",provider="local"),
                headers={"X-CSRF-Token":csrf}).status_code,200)
            self.assertEqual(len([r for r in other.get("/api/capture").json if r["asset_id"]==name]),2)

    def test_campaign_single_label_on_postgres(self):
        from sysadmin_toolkit.web import create_app
        from datetime import datetime,timezone
        import secrets
        app=create_app(None,postgres_dsn=DSN);client=app.test_client()
        headers={"X-CSRF-Token":re.search(rb'name="csrf-token" content="([^"]+)"',client.get("/capture").data).group(1).decode()}
        day=datetime.now(timezone.utc).date().isoformat()
        result=client.post("/api/campaigns",json={"name":"PG test","site_id":"demo","starts_on":day,"ends_on":day},headers=headers)
        self.assertEqual(result.status_code,201,result.json)
        campaign=result.json["id"]
        def queue():
            return client.post("/api/capture/queue",data={"capture_mode":"it","site_id":"demo","campaign_id":campaign,
                "client_key":secrets_key,"client_operator":"local-demo",
                "label":(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"label.png")},headers=headers)
        secrets_key=secrets.token_hex(16)
        result=queue()
        self.assertEqual(result.status_code,201,result.json)
        key=result.json["id"];self.assertEqual(queue().json["id"],key);self.assertTrue(app.extensions["inventory_job_tick"]())
        self.assertEqual(client.post(f"/api/capture/{key}/state",headers=headers,json={"usage":"used","condition":"unknown"}).status_code,200)
        self.assertEqual(client.post(f"/api/capture/{key}/resolve",headers=headers,json={"asset_id":"PG-"+secrets.token_hex(8),"name":"Test device"}).status_code,200)
        result=client.post(f"/api/campaigns/{campaign}/close",headers=headers,json={})
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(len(result.json["report"]["unexpected"]),1)
        self.assertEqual(queue().json["id"],key)
        self.assertEqual(client.get(f"/api/campaigns/{campaign}/export.xlsx").status_code,200)

    def test_https_mode_requires_correct_host_and_proxy(self):
        from sysadmin_toolkit.auth import hash_password
        from sysadmin_toolkit.web import create_app
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "auth.json"
            config.write_text(json.dumps({"local_users":{"admin":{"password_hash":hash_password("demo-password-123"),"roles":["admin"]}}}))
            app = create_app(None, auth_config=config, postgres_dsn=DSN,
                             server_config={"host":"inventory.example.test","secret":"test-only-secret-at-least-32-characters"})
            client = app.test_client()
            self.assertEqual(client.get("/login",base_url="http://inventory.example.test").status_code,400)
            self.assertEqual(client.get("/login",base_url="https://other.example.test").status_code,400)
            page = client.get("/login",base_url="http://inventory.example.test",
                              headers={"X-Forwarded-Proto":"https"})
            self.assertEqual(page.status_code,200)
            self.assertIn("Secure",page.headers["Set-Cookie"])
            self.assertIn("max-age",page.headers["Strict-Transport-Security"])


if __name__=="__main__":
    unittest.main()
