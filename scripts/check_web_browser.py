"""Optional local browser end-to-end smoke test against an isolated registry."""
import argparse
import tempfile
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.web import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--browser-executable", type=Path)
    parser.add_argument("--screenshots", type=Path,
                        help="Optional directory for screenshots (synthetic sample only)")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(Path(directory) / "test.sqlite3", args.model)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                launch = {"headless": True}
                if args.browser_executable:
                    launch["executable_path"] = str(args.browser_executable)
                browser = playwright.chromium.launch(**launch)
                page = browser.new_page(viewport={"width": 1440, "height": 1080},
                                        accept_downloads=True)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.wait_for_function("document.getElementById('total-count').textContent === '0'")
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "overview.png"), full_page=True)
                page.locator("#image-input").set_input_files(str(ROOT / "examples" / "workspace-cc0.jpg"))
                page.locator("#use-ocr").uncheck()
                page.get_by_role("button", name="Analyze photo").click()
                page.get_by_role("button", name="Review & add").first.wait_for(timeout=15000)
                assert page.get_by_role("button", name="Review & add").count() == 2
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "analysis.png"), full_page=True)
                page.get_by_role("button", name="Review & add").first.click()
                page.get_by_label("Asset ID").fill("MOU-001")
                page.get_by_label("Location", exact=True).fill("Demo office")
                page.get_by_role("button", name="Save equipment").click()
                page.get_by_text("MOU-001", exact=True).wait_for()
                page.get_by_role("button", name="Edit", exact=True).click()
                page.get_by_label("Location", exact=True).fill("Test office")
                page.get_by_role("button", name="Save equipment").click()
                page.get_by_text("Test office", exact=True).wait_for()
                with page.expect_download() as download:
                    page.get_by_role("link", name="Export Excel").click()
                assert download.value.suggested_filename == "inventory.xlsx"
                page.locator("#search").fill("nonexistent")
                page.get_by_text("No records match your filters.").wait_for()
                page.locator("#search").fill("")
                page.get_by_text("MOU-001", exact=True).wait_for()
                assert not errors, errors
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "mobile.png"), full_page=True)
                print("Browser smoke passed: real detection, review, add/edit, Excel, search, mobile layout")
                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
