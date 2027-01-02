"""Verify fast and deferred mobile review with synthetic evidence and mocked OCR."""
import argparse
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.web import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable")
    args = parser.parse_args()
    ocr = {
        "metadata": {"manufacturer": "Demo", "model": "Test-1"},
        "serial_candidates": ["SYN-001"], "label_kind": "computer",
        "ocr_text": "Model: Test-1", "barcodes": {},
    }
    with tempfile.TemporaryDirectory() as work, patch(
        "sysadmin_toolkit.vision.analyze_label", return_value=ocr
    ):
        app = create_app(Path(work) / "registry.sqlite3")
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as pw:
                options = {"headless": True}
                if args.browser_executable:
                    options["executable_path"] = args.browser_executable
                browser = pw.chromium.launch(**options)
                page = browser.new_page(viewport={"width": 390, "height": 844})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url + "/capture")
                expect(page.locator("#outbox-status")).to_contain_text("All captures")
                page.locator("#site").select_option("demo")
                page.locator('[name="capture_mode"][value="it"]').check()

                def capture(fast):
                    page.locator("#label-file").set_input_files(ROOT / "examples/synthetic-label.png")
                    expect(page.locator("#save-status")).to_contain_text("Label saved")
                    page.locator('[name="usage"][value="used"]').check()
                    page.locator('[name="condition"][value="working"]').check()
                    if fast:
                        assert app.extensions["inventory_job_tick"]()
                    page.locator("#save").click()
                    expect(page.locator("#save-status")).to_contain_text("Status saved")

                capture(True)
                review = page.locator("#quick-review")
                expect(review).to_be_visible()
                expect(review.locator(".review-evidence img")).to_have_count(1)
                page.wait_for_function(
                    'document.querySelector("#quick-review img").naturalWidth > 0'
                )
                expect(review.locator('[name="model"]')).to_have_value("Test-1")
                expect(review.locator('[name="serial_number"]')).to_have_value("SYN-001")
                review.locator('[name="asset_id"]').fill("DEMO-A")
                review.locator('[name="model"]').fill("Corrected")
                review.get_by_role("button", name="Confirm reviewed record").click()
                expect(review).not_to_be_visible()
                expect(page.locator("#history .confirmed")).to_have_count(1)
                assert page.request.get(url + "/api/assets").json()[0]["model"] == "Corrected"

                capture(False)
                expect(page.locator("#history .processing")).to_have_count(1)
                page.wait_for_timeout(2300)
                assert app.extensions["inventory_job_tick"]()
                expect(page.locator("#history .pending")).to_have_count(1)
                expect(review).not_to_be_visible()
                page.locator("#history").get_by_role("button", name="Review equipment").click()
                expect(review).to_be_visible()
                expect(review.locator('[name="serial_number"]')).to_have_value("SYN-001")
                page.locator("#quick-close").click()
                expect(review).not_to_be_visible()
                expect(page.locator("#history .pending")).to_have_count(1)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                browser.close()
        finally:
            server.shutdown()
    print("Capture review: fast modal, evidence, edit, confirm, deferred review, close verified")


if __name__ == "__main__":
    main()
