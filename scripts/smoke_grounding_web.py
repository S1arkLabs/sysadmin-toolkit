"""Real, local Grounding DINO / OCR / SQLite integration smoke on public fixtures."""
import argparse
import io
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.core import InputError


def expect(response, status):
    if response.status_code != status:
        raise InputError(f"Expected HTTP {status}, got {response.status_code}")
    return response.json


def require(condition, message):
    if not condition:
        raise InputError(message)


def smoke(model_dir, device):
    import torch
    from sysadmin_toolkit.web import create_app
    if device == "cuda" and not torch.cuda.is_available():
        raise InputError("CUDA unavailable")
    if not shutil.which("tesseract"):
        raise InputError("Install Tesseract with English traineddata")
    def timed(action):
        if device == "cuda":
            torch.cuda.synchronize()
        start = time.perf_counter()
        result = action()
        if device == "cuda":
            torch.cuda.synchronize()
        return result, round(time.perf_counter() - start, 3)

    report = {"scope": "public/synthetic fixture smoke, not an accuracy benchmark",
              "hardware": torch.cuda.get_device_name(0) if device == "cuda" else "CPU",
              "torch": str(torch.__version__), "device": device}
    with tempfile.TemporaryDirectory(prefix="s1ark-web-smoke-") as directory:
        db = Path(directory) / "inventory.sqlite"
        app, report["load_seconds"] = timed(lambda: create_app(
            db, grounding_model_dir=model_dir, grounding_device=device))
        client = app.test_client()
        page = client.get("/")
        require(page.status_code == 200 and b"Grounding DINO Tiny (pilot)" in page.data,
                "Detector is not visible in dashboard")
        match = re.search(rb'name="csrf-token" content="([^"]+)"', page.data)
        require(match is not None, "Missing CSRF token")
        headers = {"X-CSRF-Token": match[1].decode()}
        public = (ROOT / "examples/workspace-cc0.jpg").read_bytes()
        label = (ROOT / "examples/synthetic-label.png").read_bytes()
        result, elapsed = timed(lambda: expect(client.post("/api/analyze", headers=headers,
            data={"image": (io.BytesIO(public), "workspace.jpg"), "detection": "true"}), 200))
        detection = result["detection"]
        require(detection["review_required"] and "image" not in detection, "Invalid detection response")
        require(bool(detection["detections"]), "No review candidates in the public workspace fixture")
        report["dashboard"] = {"seconds": elapsed, "counts": detection["counts"],
                               "detections": detection["detections"]}
        queued = expect(client.post("/api/capture/queue", headers=headers,
            data={"site_id": "demo", "capture_mode": "ordinary", "no_label": "true",
                  "overview": (io.BytesIO(public), "workspace.jpg")}), 201)
        key = queued["id"]
        require(not client.get("/api/assets").json, "Unreviewed asset was inserted")
        tick, elapsed = timed(app.extensions["inventory_job_tick"])
        require(tick, "No queue job processed")
        row = next(r for r in client.get("/api/capture").json if r["id"] == key)
        require(row["status"] in ("failed", "pending"), "Unexpected review status")
        require(not client.get("/api/assets").json, "Unreviewed asset was inserted")
        require(client.get("/api/capture/" + key + "/overview").status_code == 200,
                "Overview evidence is unavailable")
        report["overview_queue"] = {"seconds": elapsed, "status": row["status"],
                                    "proposed_kind": row["kind"], "job_error": row["job_error"]}
        # Multi-object fixture: explicitly select one asset, never treat candidates as ground truth.
        expect(client.post("/api/capture/" + key + "/resolve", headers=headers,
            json={"asset_id": "DEMO-OVERVIEW", "name": "Reviewed keyboard", "kind": "keyboard"}), 200)
        report["overview_queue"]["confirmed_using_manual_review"] = True

        queued2 = expect(client.post("/api/capture/queue", headers=headers,
            data={"site_id": "demo", "capture_mode": "it", "usage": "used", "condition": "working",
                  "label": (io.BytesIO(label), "label.png")}), 201)
        key2 = queued2["id"]
        tick, elapsed = timed(app.extensions["inventory_job_tick"])
        require(tick, "No label job processed")
        row2 = next(r for r in client.get("/api/capture").json if r["id"] == key2)
        require(row2["status"] == "pending", "Label fixture failed OCR review")
        require(row2["serial_number"] == "DEMO123456", "Synthetic serial not recognized exactly")
        require(client.get("/api/capture/" + key2 + "/label").status_code == 200,
                "Label evidence is unavailable")
        report["label_queue"] = {"seconds": elapsed, "status": row2["status"],
                                 "serial_number": row2["serial_number"], "proposed_kind": row2["kind"]}
        expect(client.post("/api/capture/" + key2 + "/resolve", headers=headers,
            json={"asset_id": "DEMO-LABEL", "name": "Reviewed label", "kind": "computer"}), 200)
        report["label_queue"]["confirmed_using_manual_review"] = True
        reopened = create_app(db).test_client()
        assets = reopened.get("/api/assets").json
        require({a["asset_id"] for a in assets} == {"DEMO-OVERVIEW", "DEMO-LABEL"},
                "Registry did not persist both reviewed assets")
        report["persisted_assets"] = len(assets)
        report["smoke_passed"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--output", type=Path, required=True, help="New report file, never overwritten")
    args = parser.parse_args()
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("Choose a new report file in an existing directory")
    try:
        report = smoke(args.model_dir, args.device)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
    except (InputError, OSError, ImportError) as exc:
        print(f"Smoke failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
