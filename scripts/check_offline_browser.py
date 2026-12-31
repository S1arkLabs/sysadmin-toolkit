"""Synthetic mobile outbox regression: disconnect, reload, lost acknowledgement."""
import argparse
import json
from datetime import datetime,timezone
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sysadmin_toolkit.web import create_app


def auth_switch(browser,tmp):
    from sysadmin_toolkit.auth import hash_password
    config=Path(tmp)/"auth.json"
    password="synthetic-password-123"
    encoded=hash_password(password)
    config.write_text(json.dumps({"local_users":{name:{"password_hash":encoded,"roles":["collector"]} for name in ("alice","bob")}}))
    app=create_app(Path(tmp)/"auth.sqlite",auth_config=config)
    server=make_server("127.0.0.1",0,app,threaded=True)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url=f"http://127.0.0.1:{server.server_port}"
    context=browser.new_context()
    page=context.new_page()
    def login(name):
        page.goto(url+"/login")
        page.locator('[name="username"]').fill(name)
        page.locator('[name="password"]').fill(password)
        page.get_by_role("button",name="Sign in").click()
        expect(page.locator("body")).to_have_attribute("data-operator","local:"+name)
    try:
        login("alice")
        page.locator("#site").select_option("demo")
        page.route("**/api/capture/queue",lambda route:route.abort())
        page.locator("#overview-file").set_input_files(ROOT/"examples/workspace-cc0.jpg")
        page.locator("#label-file").set_input_files(ROOT/"examples/synthetic-label.png")
        page.locator("#save").click()
        expect(page.locator("#save-status")).to_contain_text("Photos saved on this device")
        second=context.new_page()
        second.route("**/api/capture/queue",lambda route:route.abort())
        second.goto(url+"/capture")
        expect(second.locator("body")).to_have_attribute("data-operator","local:alice")
        page.once("dialog",lambda dialog:dialog.accept())
        page.locator("#logout").click()
        expect(page.locator("#login-form")).to_be_visible()
        expect(second.locator("#login-form")).to_be_visible()
        login("bob")
        expect(page.locator("#outbox-status")).to_contain_text("All captures synchronized")
        assert page.request.get(url+"/api/capture").json()==[]
        assert page.evaluate("InventoryOutbox.list('local:bob').then(r=>r.length)")==0
        page.locator("#logout").click()
        expect(page.locator("#login-form")).to_be_visible()
        page.unroute("**/api/capture/queue")
        login("alice")
        expect(page.locator("#outbox-status")).to_contain_text("All captures synchronized")
        rows=page.request.get(url+"/api/capture").json()
        assert len(rows)==1 and rows[0]["operator"]=="local:alice"
        print("PASS: logout/session switch across tabs, isolated local queue and correct owner retry.")
    finally:
        context.close();server.shutdown()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        app=create_app(Path(tmp)/"db.sqlite")
        server=make_server("127.0.0.1",0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as p:
                opts={"headless":True}
                if args.browser_executable: opts["executable_path"]=args.browser_executable
                browser=p.chromium.launch(**opts)
                context=browser.new_context(viewport={"width":390,"height":844})
                page=context.new_page()
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(url+"/capture")
                expect(page.locator("#outbox-status")).to_contain_text("All captures")
                page.locator("#site").select_option("demo")
                context.set_offline(True)
                page.locator('input[name="capture_mode"][value="it"]').check()
                page.locator("#label-file").set_input_files(ROOT/"examples/synthetic-label.png")
                expect(page.locator("#save-status")).to_contain_text("Label saved locally")
                assert not page.evaluate("InventoryOutbox.list('other').then(rows=>rows.length)")
                # Reconnect but keep uploads blocked while reloading the incomplete IT draft.
                page.route("**/api/capture/queue",lambda route:route.abort())
                context.set_offline(False)
                page.reload()
                expect(page.locator("#save-status")).to_contain_text("Recovered locally saved IT capture")
                page.locator('input[name="usage"][value="unused"]').check()
                page.locator('input[name="condition"][value="working"]').check()
                page.locator("#save").click()
                expect(page.locator("#save-status")).to_contain_text("Status saved locally")
                assert page.evaluate("InventoryOutbox.list('local-demo').then(rows=>rows.length)")==1
                # Server commits the request, but the client never receives the response.
                page.unroute("**/api/capture/queue")
                def lost_ack(route):
                    response=route.fetch()
                    assert response.status==201
                    route.abort()
                page.route("**/api/capture/queue",lost_ack,times=1)
                page.locator("#sync-outbox").click()
                expect(page.locator("#outbox-status")).to_contain_text("sync pending")
                assert len(page.request.get(url+"/api/capture").json())==1
                page.reload()
                expect(page.locator("#outbox-status")).to_contain_text("All captures synchronized")
                rows=page.request.get(url+"/api/capture").json()
                assert len(rows)==1 and rows[0]["usage"]=="unused" and rows[0]["condition"]=="working"
                assert not page.evaluate("InventoryOutbox.list('local-demo').then(rows=>rows.length)")
                assert not errors,errors
                # The worker must provide only a generic offline navigation page.
                page.wait_for_function("navigator.serviceWorker.controller !== null")
                context.set_offline(True)
                page.reload()
                expect(page.locator("h1")).to_contain_text("Offline")
                assert not page.locator("#capture-form").count()
                context.set_offline(False)
                page.reload()
                expect(page.locator("#outbox-status")).to_contain_text("All captures synchronized")
                # Capture against a campaign that closes before the photos reach the server.
                csrf=page.locator('meta[name="csrf-token"]').get_attribute("content")
                day=datetime.now(timezone.utc).date().isoformat()
                campaign=page.request.post(url+"/api/campaigns",headers={"X-CSRF-Token":csrf},
                    data={"name":"Synthetic campaign","site_id":"demo","starts_on":day,"ends_on":day}).json()["id"]
                page.reload()
                page.locator("#site").select_option("demo")
                expect(page.locator("#campaign option[value='"+campaign+"']")).to_have_count(1)
                page.locator("#campaign").select_option(campaign)
                page.route("**/api/capture/queue",lambda route:route.abort())
                page.locator('input[name="capture_mode"][value="ordinary"]').check()
                page.locator("#overview-file").set_input_files(ROOT/"examples/workspace-cc0.jpg")
                page.locator("#label-file").set_input_files(ROOT/"examples/synthetic-label.png")
                page.locator("#save").click()
                expect(page.locator("#save-status")).to_contain_text("Photos saved on this device")
                assert page.request.post(url+"/api/campaigns/"+campaign+"/close",headers={"X-CSRF-Token":csrf},data={}).ok
                page.unroute("**/api/capture/queue")
                page.locator("#sync-outbox").click()
                expect(page.get_by_text("Sync blocked",exact=False)).to_be_visible()
                page.once("dialog",lambda dialog:dialog.accept())
                page.get_by_role("button",name="Move to current inventory").click()
                expect(page.locator("#outbox-status")).to_contain_text("All captures synchronized")
                rows=page.request.get(url+"/api/capture").json()
                assert len(rows)==2 and all(not row["campaign_id"] for row in rows)
                assert not errors,errors
                print("PASS: offline evidence, generic offline fallback, draft recovery, lost acknowledgement, closed-campaign repair.")
                auth_switch(browser,tmp)

                browser.close()
        finally:
            server.shutdown()


if __name__=="__main__":
    main()
