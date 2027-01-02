# SysAdmin Toolkit

Offline, review-first tools for IT administrators managing Windows endpoints,
Active Directory and mixed device inventories. No credentials, network scan or directory connection. The core has no runtime dependencies; optional local vision uses Tesseract and YOLOX-Tiny via ONNX Runtime.

[Русская документация](docs/README.ru.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## What works in v0.4.0

- **AD OU planner:** map a computer naming convention to site and role OUs;
  export move candidates, existing placements and exceptions for human review.
- **Inventory diff:** compare two CSV snapshots by stable asset ID; detect
  additions, missing entries, changes of location, address, name or device type.
- **Inventory Vision:** local LSTM OCR reads photographed asset labels and
  proposes matches by exact asset ID or explicitly labeled manufacturer serial.
  [Installation and usage](docs/vision.md).
- **Inventory Detect:** detect laptops, display candidates, mice, keyboards and
  phones with local YOLOX-Tiny object detection; review bounding boxes and counts.
  [Installation and usage](docs/detection.md).
- **Inventory AI web dashboard:** local photo analysis, reviewable bounding
  boxes, persistent SQLite equipment registry, editing, search, CSV and XLSX
  exports. [Web setup and limitations](docs/web.md).
- JSON output for automation; spreadsheet-friendly CSV for AD plans.

This is an offline planner, not an AD management console. It does not apply
moves, check OU existence, resolve LDAP distinguished names, deploy agents,
detect printers over the network, or save user passwords.

## Inventory AI quick demo (no GPU or domain required)

```sh
python -m pip install ".[web,labels]"
python scripts/run_inventory_lab.py
```

Set a new test-only password for `demo-admin` on first launch, then open
http://127.0.0.1:8765/capture (append `?lang=ru` for Russian).
The authenticated loopback demo stores its own SQLite database and fictional
branch/room configuration under ignored `private/local-lab`. Subsequent
launches reuse the configuration without overwriting it. Install Tesseract 5
and its language data for local OCR; use `--ocr-lang eng+rus` when both
languages are installed. Manual capture works without OCR or an object detector.
Do not expose the demo to a LAN; use the [HTTPS lab guide](docs/server.md)
for tablet and AD testing. Use only synthetic data.

## Quick start

Python 3.10+; run from the repository root (no installation required).

```sh
python -m sysadmin_toolkit ad-plan --computers examples/computers.csv --policy examples/policy.json
python -m sysadmin_toolkit ad-plan --computers examples/computers.csv --policy examples/policy.json --format csv --output plan.csv
python -m sysadmin_toolkit inventory-diff --before examples/inventory-before.csv --after examples/inventory-after.csv
python -m unittest discover -s tests -v
```

The samples use fictional names and documentation-only IPs. The optional OCR demo
requires Tesseract 5 with English traineddata:

```sh
python -m sysadmin_toolkit inventory-vision --image examples/synthetic-label.png --inventory examples/vision-inventory.csv
```

The OCR report is review-only and never updates the inventory. See [vision documentation](docs/vision.md) for limitations and installation.

The first command produces one keep, one move candidate, and three review
records. Inventory diff reports one added device, one missing device and one
changed printer. A missing record does not prove a device was decommissioned.

The optional YOLOX demo requires the detection extra and separately downloaded
model weights (see [detection documentation](docs/detection.md)):

```sh
python -m pip install ".[detection]"
python -m sysadmin_toolkit inventory-detect --model models/yolox_tiny.onnx --image examples/workspace-cc0.jpg
```

Run the local browser dashboard (install optional packages first):

```sh
python -m pip install ".[web,detection]"
python -m sysadmin_toolkit web --model models/yolox_tiny.onnx
```

Open http://127.0.0.1:8765. The local-only app is not a multi-user server.

## Input format

AD CSV: `name,current_ou` (current parent distinguished name, not full computer DN).
Quote values containing commas. Policy JSON defines a trusted local regular
expression with named captures `site` and `role`, and maps uppercase codes to
site paths and role OU prefixes. Desired OU is the role prefix plus site path.
Windows-style names are limited to 15 ASCII letters, digits or hyphens.
DN comparison is case-insensitive text matching, not full LDAP normalization.
Check candidates and linked GPOs in a lab before taking action independently.

Inventory CSV: `asset_id,kind,name,location,address`. Keep asset IDs stable;
case-insensitive duplicate or blank IDs are errors rather than silently merged.
Addresses are opaque inventory strings (not validated or probed). CSV is UTF-8
or UTF-8 BOM; extra columns are ignored by reports. Results use deterministic
ordering. Use JSON for lossless report values. CSV export prefixes potential
spreadsheet formulas with an apostrophe.

`--output` creates a new file only. Exit 0 means the report was generated,
not that the input had no review findings. Exit 1 means invalid input or I/O
failure; argument errors exit 2. Treat policies as trusted local configuration.

## Collecting data

See [Windows export examples](docs/windows-export.md) for read-only collection.
No real organization data should be committed to this repository.

## Development

Run the tests above. CI is configured for Windows and Linux with Python 3.10,
3.12 and 3.13; Linux CI installs Tesseract for real OCR tests. Windows CI
runs the core tests and skips OCR integration when Tesseract is unavailable.
Additional Linux jobs test detector preprocessing, decoding, and the web registry API with optional packages; real YOLOX inference can be tested locally with the supplied fixture
and the externally downloaded model. Optional local installation:
`python -m pip install .`. License: MIT.

Roadmap: IT-specific object detection training (printers, PCs, servers, network equipment) and QR scanning, validated AD lab integration, thin-client setup profiles without
credentials, and deployment planning for remote-management agents.

### Mobile capture (development)

The mobile single-label, two-photo and group capture development prototype is documented in
[docs/mobile-capture.md](docs/mobile-capture.md). It is local-only and is
not yet an authenticated corporate service.

Authenticated deployment candidate: [docs/server.md](docs/server.md).

Custom model training and Kaggle: [docs/training.md](docs/training.md).
