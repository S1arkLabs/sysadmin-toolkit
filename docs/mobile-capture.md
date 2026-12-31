# Mobile inventory capture — development prototype

## Run the local demo

```sh
python -m pip install ".[web,detection]"
python -m sysadmin_toolkit web --sites examples/sites.json --model models/yolox_tiny.onnx
```

Open http://127.0.0.1:8765/capture on the same machine. The example branches are
fictional; their coordinates deliberately do not identify a real business.
Without a model or Tesseract, the manual two-photo workflow still works.

1. Open the rear-facing camera in the browser or use the native image picker.
2. Take a general photo of one asset and a different photo of its identification label.
3. Analysis starts automatically after the second photo. Explicitly labeled manufacturer, model, inventory ID and additional text such as manufacturing date or voltage may be suggested. Edit any field inline if necessary; no per-field confirmation.
4. Select the branch; the browser can attempt GPS automatically or on request.
   A fix is accepted only when its uncertainty circle is within one geofence
   and does not intersect another. If ambiguous, choose the branch manually.
5. The room is optional. The same branch/room is retained for the next item.
6. Save. The registry and evidence history are updated in one SQLite transaction.
   A known new ID and name can be saved directly. Missing identity or duplicate candidates from the mobile UI are saved as pending observations with both images, without creating or changing an authoritative asset. An auditor or administrator can subsequently resolve pending observations; matching an existing ID requires explicit confirmation at review.

By default batch mode uploads both images once a branch is selected, then permits the next capture after server acknowledgement. A persistent database-backed worker processes the images. A completed result within two seconds may open a quick review dialog if the user has not started the next item; slower results appear in the queue. Blue means processing, red failed (retry or edit), yellow pending confirmation, green confirmed. Uncheck batch mode to use the synchronous/manual workflow above. Failed jobs retain both photos. A collector can confirm their own queued new asset; duplicate IDs require an auditor. A stopped worker can reclaim abandoned jobs after five minutes. This is a pilot queue, not yet load-tested for multiple branches.

Automated OCR excludes obvious credential-bearing lines on a best-effort basis, not as guaranteed redaction. Original evidence remains sensitive and must not be published. Training and validation use synthetic or explicitly licensed public material.

Manufacturer, model and optional description are also stored in the registry and observation history, and exported with CSV/XLSX. OCR suggestions are only taken from explicitly labeled high-confidence lines; the raw text and photos remain available for review.

The original files (JPEG, PNG or WebP) are saved as database BLOBs together with
SHA-256 hashes, server UTC receipt time, site, location source, room and a
snapshot of confirmed equipment metadata. The captured files can be reviewed
from observation history. The demo also stores the client-submitted OCR text;
it is an unverified aid, not cryptographic proof of a model run. Exact GPS
coordinates are not recorded as fields; original images may contain embedded
EXIF metadata, including GPS, so treat the database as sensitive.

Room QR links can be generated externally with a URL such as
`http://127.0.0.1:8765/capture?site=demo-a&room=201`. The user must confirm the
location. A QR code on a door is optional, not a requirement; integrated QR
generation and scanning will be developed later. GPS and camera capabilities
require browser permission and a secure context (localhost for this demo).

## Deployment roadmap

The unauthenticated development prototype is intentionally loopback-only. A later opt-in authenticated server candidate is documented in [server.md](server.md). Do not expose it
to a LAN, a tunnel, or the internet. It records the fixed actor `local-demo`,
not an authenticated employee. No physical tablet or corporate AD was tested.

The agreed target has two UI modes: mobile/tablet capture and desktop registry.
Before any workplace trial, migrate from this single-user Flask/SQLite
prototype to a production service, with PostgreSQL migrations, protected photo
storage, HTTPS and authenticated sessions; implement and test LDAPS or a
trusted identity provider, role-based access, department-scoped authorization,
rate limits, audited updates and retention/backups. A dedicated service account
must use least privilege and secrets must stay out of public GitHub. Support a
local account mode for installations without AD. Use no workplace data for
public model development. Never create or modify corporate identities without
separate authorization.

Production timestamps should distinguish device capture time (untrusted),
server receipt time, and confirmation time. Camera files and EXIF are
user-provided evidence, not tamper-proof proof of location or capture time.
Manufacturer/model extraction, multilingual labels, room QR scanning,
spreadsheet output of observation history, and specialized equipment/furniture
training and evaluation are future milestones.

## Tests

```sh
python -m unittest discover -s tests -v
python -m pip install ".[browser-test]"
python -m playwright install chromium
python scripts/check_capture_browser.py --model models/yolox_tiny.onnx
```

The smoke test uses a simulated camera, synthetic label and public sample
photo, browser-emulated GPS, and a disposable SQLite database.
