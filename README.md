# SysAdmin Toolkit

**Inventory AI by S1arkLabs** — photo-based asset inventory for phones and
tablets, with local recognition, human review and a central equipment registry.
The repository also includes standalone, read-only sysadmin utilities for AD OU
planning and CSV inventory comparison.

[Русская документация](docs/README.ru.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Inventory workflow

- **IT equipment:** photograph the label, select usage and working condition,
  then confirm or correct recognized fields. No overview photo required.
- **Other property:** overview plus inventory label, optional extra evidence;
  an explicit no-label option and a group quantity workflow are available.
- **Review:** processing, pending review, failed and confirmed states; original
  images beside editable asset ID, serial, manufacturer, model and description.
- **Location:** branch-level GPS or manual selection; optional room QR codes.
- **Registry:** search and edit records, capture history, CSV/XLSX exports,
  campaign baseline and reconciliation reports.
- **Deployment candidate:** local accounts or AD/LDAPS, role-based access,
  PostgreSQL and HTTPS. Batch captures have a recoverable operator-bound outbox.

Local recognition uses Tesseract OCR and optional barcode decoding. YOLOX-Tiny
and opt-in Grounding DINO are available for overview photos; no detector is
needed for label-only capture. Recognition never decides physical condition or
confirms assets on behalf of an employee.

**Pilot status:** automated SQLite, PostgreSQL, Chromium and HTTPS Compose
checks exist. Live AD, a physical tablet and organization-specific deployment
acceptance remain pending. See [mobile capture](docs/mobile-capture.md),
[server setup](docs/server.md) and [pilot checklist](https://github.com/S1arkLabs/sysadmin-toolkit/issues/10).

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

## Standalone administrative tools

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

Next: validate the authenticated deployment on a physical tablet and isolated AD, then gather pilot feedback. Further model training is deferred until a specific recognition gap is observed. [Optional model development](docs/training.md).
