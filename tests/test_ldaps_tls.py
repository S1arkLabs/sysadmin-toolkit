"""Live loopback TLS + LDAP wire protocol tests with synthetic directory entries.

This uses a deliberately small LDAP fixture, not a real Active Directory server.
It does not contact external systems or create domain accounts.
"""
import importlib.util
import json
import re
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("ldap3", "flask", "PIL", "openpyxl"))
BASE = "DC=inventory,DC=example,DC=test"
DOMAIN = "inventory.example.test"
GROUP = "CN=Collectors,OU=Groups," + BASE
PASSWORD = "synthetic-ldap-password"


def certificate(directory, name, hostname):
    key, cert = directory / (name + ".key"), directory / (name + ".pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=" + hostname, "-addext", "subjectAltName=DNS:" + hostname,
                    "-keyout", str(key), "-out", str(cert)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return cert, key


class DirectoryHandler(socketserver.BaseRequestHandler):
    def handle(self):
        from ldap3.protocol.rfc4511 import LDAPMessage
        from pyasn1.codec.ber.encoder import encode
        def tlv(data):
            # LDAP wire framing is definite-length BER. Parse only the simple
            # one-octet tags emitted by this client; bound lengths to the fixture.
            if len(data)<2: raise EOFError
            tag,length=data[0],data[1];offset=2
            if length&128:
                n=length&127
                if not 1<=n<=3: raise ValueError("Invalid fixture BER length")
                if len(data)<2+n: raise EOFError
                length=int.from_bytes(data[2:2+n],"big");offset+=n
            if len(data)<offset+length: raise EOFError
            return tag,data[offset:offset+length],data[offset+length:]
        def result(message_id, kind, code=0):
            msg=LDAPMessage()
            msg["messageID"]=message_id
            value=msg["protocolOp"][kind]
            value["resultCode"]=code
            value["matchedDN"]=""
            value["diagnosticMessage"]=""
            return encode(msg)
        def entry(message_id, user, groups, actual=None):
            msg=LDAPMessage()
            msg["messageID"]=message_id
            value=msg["protocolOp"]["searchResEntry"]
            value["object"]="CN=Synthetic,"+BASE
            attrs=value["attributes"]
            for i,(name,values) in enumerate((
                    ("displayName",["Synthetic user"]),
                    ("sAMAccountName",[actual or user]),
                    ("userPrincipalName",[(actual or user)+"@"+DOMAIN]),
                    ("memberOf",groups))):
                attrs[i]["type"]=name
                for j,v in enumerate(values): attrs[i]["vals"][j]=v
            return encode(msg)
        try:
            self.request.settimeout(4)
            with self.server.tls.wrap_socket(self.request,server_side=True) as conn:
                user=None
                buffer=b""
                while True:
                    data=conn.recv(8192)
                    if not data: return
                    buffer+=data
                    if len(buffer)>65536: return
                    while buffer:
                        try: outer,payload,buffer=tlv(buffer)
                        except EOFError: break
                        if outer!=0x30: return
                        tag,mid_raw,rest=tlv(payload)
                        if tag!=2: return
                        mid=int.from_bytes(mid_raw,"big")
                        kind,op,_=tlv(rest)
                        if kind==0x60:
                            _,version,rest=tlv(op)
                            _,name,rest=tlv(rest)
                            auth,secret_raw,_=tlv(rest)
                            if version!=b"\x03" or auth!=0x80: return
                            upn=name.decode()
                            secret=secret_raw.decode()
                            valid=upn.endswith("@"+DOMAIN) and secret==PASSWORD
                            user=upn.split("@",1)[0] if valid else None
                            conn.sendall(result(mid,"bindResponse",0 if valid else 49))
                        elif kind==0x63:
                            if user is None:
                                conn.sendall(result(mid,"searchResDone",50));continue
                            _,base,_=tlv(op)
                            if base.decode()!=BASE:
                                conn.sendall(result(mid,"searchResDone",32));continue
                            groups=[] if user=="outsider" else [GROUP]
                            actual="different" if user=="mismatch" else None
                            conn.sendall(entry(mid,user,groups,actual))
                            if user=="ambiguous": conn.sendall(entry(mid,user,groups))
                            conn.sendall(result(mid,"searchResDone"))
                        elif kind==0x42: return
                        else: return
        except (ssl.SSLError,OSError,EOFError,ValueError):
            # Rejected trust, hostname mismatch and client disconnect are expected.
            return


@unittest.skipUnless(HAS_DEPS and shutil.which("openssl"),"optional LDAPS wire-test dependencies unavailable")
class LDAPSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        path=Path(cls.temp.name)
        cls.cert,key=certificate(path,"trusted","localhost")
        cls.untrusted,_=certificate(path,"untrusted","localhost")
        cls.wrong,key2=certificate(path,"wrong","wrong.example.test")
        cls.servers=[]
        for cert,private in ((cls.cert,key),(cls.wrong,key2)):
            server=socketserver.ThreadingTCPServer(("127.0.0.1",0),DirectoryHandler)
            server.daemon_threads=True
            server.tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.tls.load_cert_chain(cert,private)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            cls.servers.append(server)

    @classmethod
    def tearDownClass(cls):
        for server in cls.servers: server.shutdown();server.server_close()
        cls.temp.cleanup()

    def config(self,*,server=0,ca=None):
        return {"host":"localhost","port":self.servers[server].server_address[1],
                "domain":DOMAIN,"base_dn":BASE,"ca_file":str(ca or self.cert),
                "groups":{GROUP.casefold():["collector"]}}

    def test_wire_bind_and_fail_closed(self):
        from sysadmin_toolkit.auth import ldap_identity
        identity=ldap_identity(self.config(),"alice",PASSWORD)
        self.assertEqual(identity,{"id":"ad:alice","display_name":"Synthetic user","roles":["collector"]})
        for user,secret in (("alice","wrong"),("outsider",PASSWORD),("mismatch",PASSWORD),("ambiguous",PASSWORD)):
            with self.subTest(user=user):
                self.assertIsNone(ldap_identity(self.config(),user,secret))
        self.assertIsNone(ldap_identity(self.config(ca=self.untrusted),"alice",PASSWORD))
        self.assertIsNone(ldap_identity(self.config(server=1,ca=self.wrong),"alice",PASSWORD))

    def test_http_login_real_tls_role_boundaries(self):
        from sysadmin_toolkit.web import create_app
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"auth.json"
            path.write_text(json.dumps({"ldap":self.config()}))
            app=create_app(Path(tmp)/"registry.sqlite",auth_config=path)
            client=app.test_client()
            csrf=re.search(rb'name="csrf-token" content="([^"]+)"',client.get("/login").data).group(1).decode()
            result=client.post("/api/login",json={"provider":"ldap","username":"alice","password":PASSWORD},
                               headers={"X-CSRF-Token":csrf})
            self.assertEqual(result.status_code,200,result.json)
            self.assertEqual(client.get("/api/me").json["id"],"ad:alice")
            self.assertEqual(client.get("/capture").status_code,200)
            self.assertEqual(client.get("/api/assets").status_code,403)
            self.assertEqual(client.get("/api/export.xlsx").status_code,403)

    def test_invalid_port(self):
        from sysadmin_toolkit.auth import load_auth
        from sysadmin_toolkit.core import InputError
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"auth.json"
            for value in (0,-1,65536,True,"636"):
                config=self.config();config["port"]=value
                path.write_text(json.dumps({"ldap":config}))
                with self.assertRaises(InputError): load_auth(path)


if __name__=="__main__":
    unittest.main()
