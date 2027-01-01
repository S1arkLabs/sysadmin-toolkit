import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

HAS_WEB = all(importlib.util.find_spec(m) for m in ("flask", "PIL", "openpyxl"))
HAS_LDAP = bool(importlib.util.find_spec("ldap3"))
ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "test-only-password-123"


@unittest.skipUnless(HAS_WEB, "optional web dependencies unavailable")
class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sysadmin_toolkit.auth import hash_password
        cls.encoded = hash_password(PASSWORD)

    def setUp(self):
        from sysadmin_toolkit.web import create_app
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.config = self.path / "auth.json"
        config = {"local_users": {name: {"password_hash": self.encoded, "roles": [role]} for name, role in
                                   [("alice", "collector"), ("bob", "collector"), ("audit", "auditor"), ("read", "viewer"), ("boss", "admin")]}}
        self.config.write_text(json.dumps(config))
        self.app = create_app(self.path / "registry.sqlite3", auth_config=self.config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def csrf(self, client, url="/login"):
        return re.search(rb'name="csrf-token" content="([^"]+)"', client.get(url).data).group(1).decode()

    def login(self, name, client=None, password=PASSWORD):
        client = client or self.client
        response = client.post("/api/login", json=dict(username=name,password=password,provider="local"),
                               headers={"X-CSRF-Token": self.csrf(client)})
        return response

    def capture(self, client, asset_id="A-1"):
        return client.post("/api/capture", headers={"X-CSRF-Token":self.csrf(client,"/capture")},
                           data=dict(asset_id=asset_id,kind="other",name="Demo",site_id="demo",
                                     operator="forged", overview=(io.BytesIO((ROOT/"examples/workspace-cc0.jpg").read_bytes()),"a.jpg"),
                                     label=(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"b.png")))

    def test_campaign_assignment_and_report_authorization(self):
        from datetime import datetime, timezone
        day=datetime.now(timezone.utc).date().isoformat()
        auditor=self.app.test_client()
        self.assertEqual(self.login("audit",auditor).status_code,200)
        r=auditor.post("/api/campaigns",json={"name":"Test","site_id":"demo","starts_on":day,"ends_on":day,"assignees":["local:alice"]},headers={"X-CSRF-Token":self.csrf(auditor,"/")})
        self.assertEqual(r.status_code,201,r.json)
        key=r.json["id"]
        alice=self.app.test_client();bob=self.app.test_client()
        self.login("alice",alice);self.login("bob",bob)
        self.assertEqual(len(alice.get("/api/campaigns").json),1)
        self.assertEqual(bob.get("/api/campaigns").json,[])
        self.assertEqual(alice.get("/api/campaigns/"+key).status_code,403)
        self.assertEqual(alice.get("/api/campaigns/"+key+"/export.xlsx").status_code,403)
        self.assertEqual(auditor.get("/api/campaigns/"+key+"/export.xlsx").status_code,409)
        self.assertEqual(alice.post("/api/campaigns/"+key+"/close",json={},headers={"X-CSRF-Token":self.csrf(alice,"/capture")}).status_code,403)
        self.assertEqual(bob.post("/api/capture/queue",headers={"X-CSRF-Token":self.csrf(bob,"/capture")},
            data={"capture_mode":"it","site_id":"demo","campaign_id":key,"label":(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"a.png")}).status_code,400)

    def test_queue_operator_binding(self):
        alice=self.app.test_client();bob=self.app.test_client()
        self.login("alice",alice);self.login("bob",bob)
        def queue(client,owner):
            return client.post("/api/capture/queue",headers={"X-CSRF-Token":self.csrf(client,"/capture")},
                data={"capture_mode":"it","site_id":"demo","client_key":"a"*32,"client_operator":owner,
                      "label":(io.BytesIO((ROOT/"examples/synthetic-label.png").read_bytes()),"a.png")})
        first=queue(alice,"local:alice")
        self.assertEqual(first.status_code,201,first.json)
        self.assertEqual(queue(bob,"local:alice").status_code,403)
        self.assertEqual(bob.get("/api/capture").json,[])
        self.assertEqual(queue(alice,"local:alice").json["id"],first.json["id"])
        second=queue(bob,"local:bob")
        self.assertEqual(second.status_code,201)
        self.assertNotEqual(second.json["id"],first.json["id"])
        receipt="/api/capture/outbox/"+"a"*32
        self.assertEqual(alice.get(receipt).json["id"],first.json["id"])
        self.assertEqual(bob.get(receipt).json["id"],second.json["id"])
        stale={"X-Inventory-Operator":"local%3Aalice"}
        for path in ("/api/capture","/api/campaigns","/api/me",receipt):
            response=bob.get(path,headers=stale)
            self.assertEqual(response.status_code,409)
            self.assertEqual(response.json["code"],"operator_changed")
        self.assertFalse(bob.get("/api/capture/outbox/"+"b"*32).json["received"])
        self.assertEqual(self.app.test_client().get(receipt).status_code,401)

    def test_public_offline_worker_contains_no_identity(self):
        r=self.client.get("/capture/offline-worker.js")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers["Service-Worker-Allowed"],"/capture")
        self.assertIn("no-store",r.headers["Cache-Control"])
        self.assertNotIn(b"local:alice",r.data)
        self.assertNotIn(b"caches.open",r.data)
        r.close()

    def test_password_hash(self):
        from sysadmin_toolkit.auth import hash_password, check_password
        self.assertNotEqual(hash_password(PASSWORD), self.encoded)
        self.assertTrue(check_password(PASSWORD, self.encoded))
        self.assertFalse(check_password("wrong", self.encoded))
        self.assertFalse(check_password(PASSWORD, "bad"))

    def test_requires_authentication(self):
        self.assertEqual(self.client.get("/").status_code,302)
        self.assertEqual(self.client.get("/capture").status_code,302)
        for endpoint in ("/api/assets","/api/capture","/api/export.xlsx"):
            self.assertEqual(self.client.get(endpoint).status_code,401)

    def test_login_csrf(self):
        self.assertEqual(self.client.post("/api/login",json=dict(username="alice",password=PASSWORD,provider="local")).status_code,403)

    def test_collector_scoped_history(self):
        self.assertEqual(self.login("alice").json["redirect"],"/capture")
        result = self.capture(self.client)
        self.assertEqual(result.status_code,201,result.json)
        self.assertEqual(self.client.get("/api/capture").json[0]["operator"],"local:alice")
        self.assertEqual(self.client.get("/api/assets").status_code,403)
        self.assertEqual(self.client.get("/api/export.xlsx").status_code,403)
        self.assertEqual(self.client.post("/api/capture/"+result.json["id"]+"/resolve",json={},headers={"X-CSRF-Token":self.csrf(self.client,"/capture")}).status_code,403)
        bob = self.app.test_client()
        self.assertEqual(self.login("bob",bob).status_code,200)
        self.assertEqual(bob.get("/api/capture").json,[])
        self.assertEqual(bob.get(f"/api/capture/{result.json['id']}/label").status_code,404)
        view = self.app.test_client()
        self.assertEqual(self.login("read",view).status_code,200)
        self.assertEqual(len(view.get("/api/capture").json),1)
        self.assertEqual(view.get(f"/api/capture/{result.json['id']}/label").status_code,200)

    def test_viewer_cannot_modify(self):
        self.assertEqual(self.login("read").status_code,200)
        headers={"X-CSRF-Token": self.csrf(self.client,"/")}
        self.assertEqual(self.client.post("/api/assets",json={},headers=headers).status_code,403)
        self.assertEqual(self.client.post("/api/capture",data={},headers=headers).status_code,403)
        self.assertEqual(self.client.get("/api/assets").status_code,200)

    def test_logout_revokes_copied_session(self):
        self.assertEqual(self.login("boss").status_code,200)
        token=self.client.get_cookie("session").value
        clone=self.app.test_client()
        clone.set_cookie("session",token)
        self.assertEqual(clone.get("/api/me").status_code,200)
        headers={"X-CSRF-Token":self.csrf(self.client,"/")}
        self.assertEqual(self.client.post("/api/logout",headers=headers).status_code,200)
        self.assertEqual(clone.get("/api/me").status_code,401)

    def test_rate_limit(self):
        for _ in range(8):
            self.assertEqual(self.login("alice",password="wrong").status_code,401)
        self.assertEqual(self.login("alice").status_code,429)

    def test_no_plaintext_config(self):
        from sysadmin_toolkit.auth import load_auth
        self.config.write_text(json.dumps({"local_users":{"alice":{"password_hash":PASSWORD,"roles":["collector"]}}}))
        with self.assertRaises(ValueError):
            load_auth(self.config)

    @unittest.skipUnless(HAS_LDAP,"ldap3 unavailable")
    def test_ldap_group_mapping_and_tls(self):
        from sysadmin_toolkit.auth import ldap_identity
        import ssl
        config={"host":"dc.example.test","domain":"example.test","base_dn":"DC=example,DC=test",
                "ca_file":"demo-ca.pem","groups":{"cn=inventory,dc=example,dc=test":["collector"]}}
        conn=MagicMock()
        conn.bind.return_value=True
        conn.search.return_value=True
        entry=MagicMock()
        entry.entry_attributes_as_dict={"displayName":["Test User"],"memberOf":["CN=Inventory,DC=example,DC=test"],"sAMAccountName":["alice"],"userPrincipalName":["alice@example.test"]}
        conn.entries=[entry]
        with patch("ldap3.Tls") as tls, patch("ldap3.Server") as server, patch("ldap3.Connection",return_value=conn) as connection:
            identity=ldap_identity(config,"alice",PASSWORD)
            self.assertEqual(identity["roles"],["collector"])
            self.assertEqual(tls.call_args.kwargs["validate"],ssl.CERT_REQUIRED)
            self.assertEqual(tls.call_args.kwargs["valid_names"],[config["host"]])
            self.assertTrue(server.call_args.kwargs["use_ssl"])
            self.assertFalse(connection.call_args.kwargs["auto_referrals"])
            conn.unbind.assert_called_once()
            entry.entry_attributes_as_dict["memberOf"]=[]
            self.assertIsNone(ldap_identity(config,"alice",PASSWORD))


if __name__=="__main__":
    unittest.main()
