"""Exercise the local review packet in Chromium with fictional inputs only."""
import base64
import csv
import os
from pathlib import Path
import tempfile
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright
from sysadmin_toolkit.review_packet import render_packet



def main():
    import io
    from PIL import Image
    image = Image.new("RGB", (20, 20), "white")
    buf = io.BytesIO()
    image.save(buf, format="JPEG")
    pixel = base64.b64encode(buf.getvalue()).decode("ascii")
    records = [{
        "image_id": f"{i:016x}", "split": split, "sha256": str(i)*64,
        "classes": [] if split == "val" else ["chair"], "negative": split == "val", "negative_classes": ["chair"], "creator": "</script><script>alert(1)</script>",
        "license_id": "CC0-1.0", "source_url": "https://example.invalid/photo",
        "file": f"fictional/{i}.jpg", "overlay": pixel, "preview": pixel,
    } for i, split in enumerate(("train", "val", "test"), 1)]
    with tempfile.TemporaryDirectory() as work, sync_playwright() as pw:
        packet = Path(work)/"review.html"
        packet.write_text(render_packet(records), encoding="utf-8")
        options = {"headless": True}
        if os.environ.get("REVIEW_CHROMIUM"):
            options["executable_path"] = os.environ["REVIEW_CHROMIUM"]
        browser = pw.chromium.launch(**options)
        page = browser.new_page(accept_downloads=True, viewport={"width": 390, "height": 844})
        requests = []
        errors = []
        page.on("request", lambda request: requests.append(request.url))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(packet.as_uri())
        page.locator("#approve").click()
        assert "Complete all" in page.locator("#notice").inner_text()
        for key in ("rights","privacy","boxes"):
            page.locator("#"+key).check()
        page.locator("#group").fill("chair-session-1")
        page.locator("#approve").click()
        assert "evidence URL" in page.locator("#notice").inner_text()
        page.locator("#evidence").fill("https://example.invalid/license-1")
        page.locator("#approve").click()
        assert "1 approved" in page.locator("#progress").inner_text()
        assert "none of the mapped target classes" in page.locator("#boxes-label").inner_text()
        for key in ("rights","privacy","boxes"):
            page.locator("#"+key).check()
        page.locator("#group").fill("chair-session-1")
        page.locator("#evidence").fill("https://example.invalid/license-2")
        page.locator("#approve").click()
        assert "another split" in page.locator("#notice").inner_text()
        page.locator("#group").fill("chair-session-2")
        page.locator("#approve").click()
        page.locator("#reject").click()
        assert "rejection reason" in page.locator("#notice").inner_text()
        page.locator("#notes").fill("=not a standalone asset")
        page.locator("#reject").click()
        with page.expect_download() as log:
            page.locator("#ledger").click()
        ledger = Path(work)/"ledger.csv"
        log.value.save_as(ledger)
        with ledger.open(newline="", encoding="utf-8") as stream:
            decisions = list(csv.DictReader(stream))
        assert [r["decision"] for r in decisions] == ["approved", "approved", "rejected"]
        assert decisions[-1]["notes"] == "'=not a standalone asset"
        with page.expect_download() as download:
            page.locator("#export").click()
        output = Path(work)/"review.csv"
        download.value.save_as(output)
        with output.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows)==2 and all(r["approved"]=="yes" for r in rows)
        assert [r["source_group"] for r in rows]==["chair-session-1","chair-session-2"]
        assert rows[0]["sha256"]=="1"*64
        assert [r["negative"] for r in rows] == ["no", "yes"]
        assert [r["negative_classes"] for r in rows] == ["", "chair"]
        assert [r["license_evidence_url"] for r in rows] == ["https://example.invalid/license-1", "https://example.invalid/license-2"]
        assert not errors, errors
        assert not any(url.startswith(("http:","https:")) for url in requests), requests
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
    print("Offline review browser: approvals, rejection, group isolation, CSV and no network verified")


if __name__ == "__main__":
    main()
