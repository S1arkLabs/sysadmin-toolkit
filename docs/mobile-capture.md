# Mobile inventory capture — pilot candidate

## Run the local demo

```sh
python -m pip install ".[web,labels]"
python scripts/run_inventory_lab.py
```

Set a new test-only password for demo-admin when prompted, then open
http://127.0.0.1:8765/capture on the same machine. The example branches are
fictional; their coordinates deliberately do not identify a real business.
Without a model or Tesseract, the manual two-photo workflow still works.

### Capture modes

- **IT equipment:** one label photo. As soon as the branch and photo are available, the batch workflow queues OCR; the operator selects used/not used and working/broken/uncertain while analysis runs. Next item stores these choices; the result can be reviewed immediately if ready or later. No object detector runs without an overview.
- **Ordinary property:** overview and identification label, optional third photo. Explicitly mark missing label if there is none. Save and continue queues the analysis; the branch and room are retained.
- **Group inventory:** overview and shared inventory label, optional third photo. Enter quantity (2–999999) and confirm all items legally share one inventory number. Individual identifiers must be registered individually.
- During review, missing inventory ID for an individual asset can be assigned a visibly temporary ID. Recognition does not decide working condition or usage.
- The four states are blue processing, yellow pending review, red failed (retry or edit), green confirmed. Quick review appears only when the user has not started the next item or focused another review. Pending and failed records have a Review equipment button opening the same editable card. The label photo (or overview if no label) is visible in the card; other evidence is loaded only when expanded. Closing without confirming discards unsaved edits, not the original observation.

The branch is selected manually or through a GPS fix accepted only when its uncertainty circle lies within one geofence and intersects no other. Room is optional. Camera and GPS require a secure context or localhost.

A private JSON mapping such as `{"special_equipment":"Special equipment"}` can add ordinary-property categories, using `--categories private/categories.json` or setting `INVENTORY_CATEGORIES_CONFIG=/config/categories.json` in the server configuration. These categories inherit the ordinary photo policy. No organization-specific categories are committed. Set `--ocr-lang eng+rus` (or `INVENTORY_OCR_LANG=eng+rus`) after installing the corresponding Tesseract language data. English is the default; Russian and mixed-language label parsing has synthetic tests, but recognition quality for real Russian labels is not yet validated. The optional local ZXing decoder reads QR and linear barcodes without opening their contents; see [vision.md](vision.md). Explicitly labeled MAC addresses are editable and exported separately.

### Campaigns

Auditors/admins open **Campaigns**, choose a branch and UTC date range, and optionally enter assigned authenticated operator IDs (one per line). Empty assignment means all collectors. The baseline is frozen at creation from the registry; legacy records without site IDs match the configured branch name or its room suffix. Collectors select an available campaign from the capture screen. Closing blocks while there are unconfirmed observations, then freezes a JSON report of found, missing, unexpected and quantity mismatches, including confirmed evidence identifiers. Existing assets require auditor confirmation. Closing does not remove or deactivate missing items; stock reconciliation is a human decision. Reports remain unchanged by subsequent registry edits. Frozen XLSX campaign exports are available to auditors/admins. Multi-branch scheduling remains future work; offline sync and room QR are described below.

Automated OCR excludes obvious credential-bearing lines on a best-effort basis, not guaranteed redaction. Original evidence remains sensitive and must not be published.

Manufacturer, model and optional description are also stored in the registry and observation history, and exported with CSV/XLSX. OCR suggestions are only taken from explicitly labeled high-confidence lines; the raw text and photos remain available for review.

The original files (JPEG, PNG or WebP) are saved as database BLOBs together with
SHA-256 hashes, server UTC receipt time, site, location source, room and a
snapshot of confirmed equipment metadata. The captured files can be reviewed
from observation history. The demo also stores the client-submitted OCR text;
it is an unverified aid, not cryptographic proof of a model run. Exact GPS
coordinates are not recorded as fields; original images may contain embedded
EXIF metadata, including GPS, so treat the database as sensitive.

A door QR is optional; use the configured plain-text room token described
below. Camera and GPS require browser permission and a secure context.

## Deployment and limitations

The legacy unauthenticated mode is loopback-only and records a fixed actor
`local-demo`. The authenticated pilot candidate is documented in [server.md](server.md):
local accounts or AD/LDAPS, role-based access, HTTPS, PostgreSQL and protected
evidence access. Do not expose the legacy mode to a LAN, tunnel or internet.

Before workplace use, validate the actual tablet camera/GPS, directory sign-in
and roles, storage/retention, firewall rules and recovery on authorized test
infrastructure. Keep configuration and evidence private; public fixtures are
synthetic or explicitly licensed. No physical tablet or corporate AD was tested.

Server receipt time is authoritative; device clock, photos and EXIF are
user-provided evidence, not tamper-proof proof of location or capture time.
Real-world label and overview accuracy remains to be assessed with pilot
feedback; do not treat synthetic regression results as field accuracy.

## Tests

```sh
python -m unittest discover -s tests -v
python -m pip install ".[browser-test]"
python -m playwright install chromium
python scripts/check_capture_browser.py --model models/yolox_tiny.onnx
```

The smoke test uses a simulated camera, synthetic label and public sample
photo, browser-emulated GPS, and a disposable SQLite database.

## Pilot outbox and room QR (0.12)

Batch capture stores the photo payload in IndexedDB before upload. A per-operator
random capture key makes retries safe after a lost response. An IT label may be
uploaded before the state is selected; the immutable payload and state are
replayed separately. A reload after reconnect recovers an unfinished IT draft.
Use **Sync saved captures** to retry; the app also retries while the page is open.
Errors retain the local evidence. Manual (non-batch) capture remains online-only.

Keep the application open while disconnected. After an online visit, an offline
reload shows a generic reconnect screen (0.13); it does not cache authenticated
HTML, account information or photos. The authenticated page must load again before
new capture or synchronization. A first visit offline is not supported.
Browser storage is not encrypted by the app and can be evicted by the browser;
use managed tablets with device encryption, adequate storage, a dedicated
browser profile and one active capture tab. Do not clear browser data until the
queue is empty. Sign-out warns about outstanding records; only the same account
can sync them. This is app-level partitioning, not protection from local device
administrators. A closed campaign or invalid data may block a queued item. From version 0.13,
blocked records are listed individually and are not continuously retried. After
an explicit decision, an unavailable campaign can be changed to current inventory
using the same capture key; if the server already received the original payload,
the original is replayed rather than allocating a duplicate. Consult the auditor
before moving campaign evidence. You can retry or explicitly remove a blocked
local copy after checking server receipt; removal never deletes a server record.
A local copy with no server receipt is the only copy and removal loses the photos.
Sign-out or sign-in in another tab invalidates capture pages; stale operator API
requests are rejected. Device administrators can still inspect browser storage.
Unsubmitted photos (not yet committed to the outbox) may be lost on tab close or
a session switch; finish saving before leaving the page. The authoritative timestamp is server receipt time, not an
unverified device clock.

Select English or Русский from the capture page; API values remain the same.
Some server errors, equipment type names and the administrative registry remain
English in this development version.

Add optional room mappings to an organization's private sites JSON, e.g.
`"rooms": {"r101":"Room 101"}` in a site with ID `demo-a`.
Print a QR encoding **plain text** `S1ARKROOM:v1:demo-a:r101` using an offline
QR generator. The capture page scans a photo using the optional `labels`
dependency and accepts only known site/room pairs. No QR URL is opened.
A QR is a location hint, not authentication or proof of presence; confirm the
location and fall back to manual branch or GPS when needed.

Closed campaign reports support auditor-only XLSX download. The workbook is
generated from the frozen snapshot, not today's registry. It contains summary,
missing, unexpected, quantity mismatches and confirmed observations.

Validation: run `python -m unittest discover -s tests -v` and
`python scripts/check_offline_browser.py` (Playwright Chromium installed).
PostgreSQL requires a disposable database; never use a corporate database.
Live AD, physical tablet and real model validation remain separate
[lab task #4](https://github.com/S1arkLabs/sysadmin-toolkit/issues/4) and
[model task #5](https://github.com/S1arkLabs/sysadmin-toolkit/issues/5).
