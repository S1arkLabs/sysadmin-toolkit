"""Verify local login and logout through the actual browser UI."""
import argparse
import json
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sysadmin_toolkit.auth import hash_password
from sysadmin_toolkit.web import create_app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        config=Path(tmp)/"auth.json"
        config.write_text(json.dumps({"local_users":{"collector":{"password_hash":hash_password("test-only-password"),"roles":["collector"]}}}))
        server=make_server("127.0.0.1",0,create_app(Path(tmp)/"test.sqlite",auth_config=config),threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as p:
                opts={"headless":True}
                if args.browser_executable:
                    opts["executable_path"]=str(args.browser_executable)
                browser=p.chromium.launch(**opts)
                page=browser.new_page(viewport={"width":390,"height":844})
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                expect(page.get_by_role("heading",name="Sign in")).to_be_visible()
                page.get_by_label("Username").fill("collector")
                page.get_by_label("Password").fill("test-only-password")
                page.get_by_role("button",name="Sign in").click()
                expect(page.get_by_role("heading",name="Inventory capture")).to_be_visible()
                page.get_by_role("button",name="Sign out").click()
                expect(page.get_by_role("heading",name="Sign in")).to_be_visible()
                assert not errors,errors
                assert page.request.get(f"http://127.0.0.1:{server.server_port}/api/capture").status==401
                browser.close()
                print("Authenticated browser smoke passed: login, collector redirect, logout, API denied")
        finally:
            server.shutdown()


if __name__=="__main__":
    main()
