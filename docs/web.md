# Inventory AI web dashboard

A local single-user browser interface for reviewing equipment detected in photos
and maintaining a persistent inventory. The web app binds only to 127.0.0.1.
It is not a network-facing or multi-user production service.

## Installation

From the repository root, use a virtual environment and install the optional
web and detection dependencies:

```sh
python -m pip install ".[web,detection]"
```

Download the separately distributed official YOLOX-Tiny model as described in
[detection.md](detection.md). Install Tesseract for label OCR as described in
[vision.md](vision.md). Either analysis method may be used independently.

Launch the application:

```sh
python -m sysadmin_toolkit web --model models/yolox_tiny.onnx
```

Open http://127.0.0.1:8765 on the same machine. For just manual inventory and
OCR, omit `--model`. Detection will be disabled in the dashboard. OCR is
disabled when Tesseract is not installed. Use `--port 8766` if needed.

Optional: import a prior inventory CSV into a new/empty registry:

```sh
python -m sysadmin_toolkit web --database private/demo.sqlite3 --import-csv examples/vision-inventory.csv --model models/yolox_tiny.onnx
```

Import is transactional; duplicate IDs or an existing nonempty registry cause
the import to fail without partially adding records. Remove the import option
on subsequent starts.

## Workflow

1. Choose or drop a local photograph.
2. Select object detection, OCR, or both. Adjust YOLOX confidence if required.
3. Analyze. Bounding boxes are drawn from the model's real coordinates.
4. Review a proposed object or label match. Enter a unique asset ID and
   confirm the equipment record. An OCR serial is not automatically associated
   with a bounding box in a multi-object photo.
5. Search and filter your equipment, edit metadata, or export CSV / Excel.

The equipment registry is SQLite-backed; by default the database is stored
at `private/inventory.sqlite3`. Asset IDs cannot be silently changed or
overwritten. The database is the source of truth; take local backups.
Exported data is spreadsheet-safe (Excel cells use literal strings).
There is no destructive delete action in this first web version.

## Security / privacy

Only local browser access is supported. Never bind this app to a public
interface, expose it through a tunnel, deploy it on a shared host, or use it
as an authenticated multi-user server without further security work. It has
loopback host checking, CSRF token validation, a restrictive content security
policy and file size/pixel limits, but no user login or authorization layer.
Local users who can access the machine can access the application.

Uploaded photos are temporarily stored for local OCR/detection and removed
after analysis; registry records persist. Do not upload workplace information
without authorization. No network calls are made for inference, and model
weights are never fetched automatically. Install trusted dependencies and
keep the OCR/image libraries updated.

All outputs remain human-reviewed candidates. Stock YOLOX cannot detect
dedicated printer, system-unit or networking classes; accuracy depends on
the model, image quality and scene. OCR and detection may be wrong.

## Tests

```sh
python -m unittest discover -s tests -v
```

API tests verify database persistence, validation, duplicate IDs, editing,
CSRF, upload validation, spreadsheet-safe exports and optional real OCR/model
inference with `SYSADMIN_YOLOX_MODEL` configured (see detection.md).
The optional browser smoke test is available using a local Playwright Chromium:

```sh
python -m pip install ".[web,detection,browser-test]"
python -m playwright install chromium
python scripts/check_web_browser.py --model models/yolox_tiny.onnx
```

The browser smoke test uses a temporary database and repository CC0 sample
photo; it does not touch the user's inventory.
