"""Synthetic mobile outbox regression: disconnect, reload, lost acknowledgement."""
import argparse
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sysadmin_toolkit.web import create_app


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
                print("PASS: offline evidence, unfinished draft recovery, account partition, lost acknowledgement, one server row.")
                browser.close()
        finally:
            server.shutdown()


if __name__=="__main__":
    main()
