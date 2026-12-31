"""Browser smoke test for the local mobile capture demo (synthetic data only)."""
import argparse
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.web import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--browser-executable", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(Path(tmp) / "capture.sqlite3", args.model, sites=ROOT / "examples" / "sites.json")
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                opts = {"headless": True, "args": ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]}
                if args.browser_executable:
                    opts["executable_path"] = str(args.browser_executable)
                browser = p.chromium.launch(**opts)
                page = browser.new_page(viewport={"width": 390, "height": 844},
                                        geolocation={"latitude": .001, "longitude": .001, "accuracy": 5},
                                        permissions=["geolocation", "camera"])
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/capture")
                page.locator("#batch-mode").uncheck()
                page.get_by_role("button", name="Open camera").first.click()
                page.get_by_role("button", name="Take photo", exact=True).wait_for()
                expect(page.locator("#camera-shot")).to_be_enabled()
                page.get_by_role("button", name="Take photo", exact=True).click()
                page.locator("#overview-preview").wait_for()
                page.locator("#overview-file").set_input_files(str(ROOT / "examples" / "workspace-cc0.jpg"))
                page.locator("#label-file").set_input_files(str(ROOT / "examples" / "synthetic-label.png"))
                if page.locator("#analyze").is_enabled() or page.locator("#analysis").inner_text():
                    expect(page.locator("#analysis")).to_contain_text("Analysis complete",timeout=20000)
                page.get_by_label("Asset ID").fill("DEMO-001")
                page.get_by_label("Name", exact=True).fill("Workstation")
                if page.locator("#site").input_value() != "demo-a" and page.locator("#gps").is_enabled():
                    page.locator("#gps").click()
                expect(page.locator("#site")).to_have_value("demo-a",timeout=15000)
                page.get_by_role("button", name="Save inventory observation").click()
                page.get_by_text("Saved DEMO-001.", exact=False).wait_for()
                page.get_by_role("link", name="Equipment photo").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                assert not errors, errors
                result = page.request.get(f"http://127.0.0.1:{server.server_port}/api/capture").json()
                assert result[0]["source"] == "gps" and result[0]["room"] == ""
                print("Mobile browser passed: camera, two photo uploads, review, GPS, save, evidence links")
                # Exercise a slow queue with deterministic worker timing.
                page.locator("#batch-mode").check()
                for _ in range(2):
                    page.locator("#overview-file").set_input_files(str(ROOT / "examples" / "workspace-cc0.jpg"))
                    page.locator("#label-file").set_input_files(str(ROOT / "examples" / "synthetic-label.png"))
                    page.locator("#save").click()
                    expect(page.locator("#save-status")).to_contain_text("Photos saved")
                    expect(page.locator("#overview-preview")).to_be_hidden()
                expect(page.locator("#history .processing")).to_have_count(2)
                page.wait_for_timeout(2200)
                assert app.extensions["inventory_job_tick"]()
                assert app.extensions["inventory_job_tick"]()
                expect(page.locator("#history .pending")).to_have_count(2,timeout=20000)
                expect(page.locator("#quick-review")).not_to_be_visible()
                assert not errors, errors
                print("Background queue passed: capture next item, deferred review, preserved images")
                page.locator('input[name="capture_mode"][value="it"]').check()
                expect(page.locator("#overview-area")).to_be_hidden()
                page.locator("#label-file").set_input_files(str(ROOT / "examples" / "synthetic-label.png"))
                expect(page.locator("#save-status")).to_contain_text("Label saved")
                page.locator('input[name="usage"][value="unused"]').check()
                page.locator('input[name="condition"][value="working"]').check()
                assert app.extensions["inventory_job_tick"]()
                page.locator("#save").click()
                expect(page.locator("#save-status")).to_contain_text("Status saved")
                expect(page.locator("#label-preview")).to_be_hidden()
                rows=page.request.get(f"http://127.0.0.1:{server.server_port}/api/capture").json()
                assert rows[0]["usage"]=="unused" and rows[0]["condition"]=="working"
                assert not rows[0]["overview_sha256"] and rows[0]["label_sha256"]
                assert not errors, errors
                print("IT browser passed: single label, state selection during background analysis")

                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
