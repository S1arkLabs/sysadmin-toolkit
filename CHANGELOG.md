# Changelog

## 0.22.0 (development) — offline visual dataset review

- Resolve exact Open Images boxable class names from the official CSV without guessed MIDs.
- Private self-contained HTML packets with candidate previews, bounding boxes, source metadata and exact image hashes.
- Explicit license, privacy and annotation review with no automatic approvals; CSV batch merging checks cross-split groups.
- End-to-end synthetic GPU smoke completed on T4 in the previous version (three epochs, validated ONNX, eight held-out images, AP=0); real-data quality remains unverified.

## 0.21.0 (development) — public ONNX export API

- Replace the removed upstream private PyTorch ONNX exporter with a fixed-shape public export call.
- Disable external weight files and validate the ONNX graph before creating its integrity manifest.
- Exercise version-dependent export options and include ONNX-specific and smoke tests in detection CI.

## 0.20.0 (development) — smoke export checkpoint handling

- Allow final-epoch export only for explicitly synthetic smoke training when validation never selects a best checkpoint.
- Record checkpoint selection in the model manifest and use unbuffered subprocess logs.
- Correct the YOLOX notebook installation for preinstalled PyTorch environments.

## 0.19.0 (development) — GPU pipeline smoke fixture

- Deterministic generated COCO geometry for smoke training only; no real photos.
- Explicit synthetic training opt-in, marked evaluation results and default runtime rejection of synthetic weights.
- Kaggle CUDA preflight passed on both T4 devices; real training and evaluation remain pending.

## 0.18.0 (development) — cross-split similarity audit

- Bounded offline perceptual duplicate screening across training, validation and test images.
- Training refuses incomplete or unresolved scans; reviews are bound to the exact dataset fingerprint.
- GPU preflight runs before creating the training output directory, and the Kaggle notebook exposes the review step.

## 0.17.0 (development) — reviewed dataset acquisition

- Deterministic Open Images shortlist with no automatic approvals.
- Offline conversion of reviewed JPEGs and bounding boxes to the existing COCO training contract, with attribution, hash and split validation.
- Synthetic import integration tests; no real corpus or model weights downloaded, trained or published.

## 0.16.0 (development) — bilingual label recognition

- Recognize Russian abbreviations for explicitly labeled serial and inventory numbers; preserve leading zeroes and serial scripts.
- Filter Russian credential labels, support Russian technical descriptions and MAC-address markers.
- Separate Russian/mixed-language synthetic benchmark and actual bilingual OCR CI; English dataset unchanged.
- Dashboard honors configured OCR language. Inventory asset IDs still use the existing ASCII registry format.

## 0.15.0 (development) — reproducible OCR benchmark

- Deterministic fictional label benchmark covering rotation, skew, blur, contrast, compression and conflicting identities.
- Bounded deskew fallback for weak OCR evidence, with source-coordinate mapping.
- Record per-field accuracy, abstentions, safety checks and latency; synthetic development results are not production accuracy.

## 0.14.0 (development) — LDAPS integration verification

- Verify both returned AD account name and UPN, rejecting mismatched or ambiguous directory results.
- Optional LDAPS port (default 636), still requiring certificate and hostname validation.
- Real TLS/LDAP wire tests with a synthetic loopback fixture plus interactive read-only AD lab acceptance checker.
- Live AD and physical tablet validation remain pending.

## 0.13.0 (development) — recoverable sync and shared tablets

- Operator-bound API reads, stale-session detection and cross-tab logout/sign-in notifications.
- Local-only recovery controls for blocked captures; explicit transfer from unavailable campaign to current inventory with the original idempotency key and conflict recovery.
- Generic offline navigation fallback without caching authenticated HTML or data.
- Extended browser regression coverage for closed campaigns, offline navigation and switching authenticated operators.

## 0.12.0 (development) — pilot capture resilience

- Durable browser-local batch outbox, operator-bound idempotent uploads, recoverable IT drafts and retry after reconnect.
- Russian mobile capture labels and review states alongside English.
- Configured room QR codes with strict token validation, optional local QR decoding and manual/GPS fallback.
- Auditor-only Excel export of closed campaign snapshots; cells are literal text, not formulas.
- Browser regression script for lost acknowledgement and reconnect; not a full offline PWA.

## 0.11.0 (development) — label recognition robustness

- EXIF correction and bounded right-angle OCR fallback, with evidence mapped back to the upright image.
- Explicit Service Tag, multiple MAC addresses, NAS and server label hints; manufacturer/model suggestions remain reviewable.
- Local optional ZXing QR/barcode decoding: only exact known identities or corroborated label fields; unknown payloads retained only as counts, never opened.
- MAC addresses in registry, observations, campaign reports and exports.
- Disable ONNX Runtime telemetry before session construction.

## 0.10.0 (development) — capture modes and campaigns

- IT single-label capture with independent usage and condition selected during recognition.
- Ordinary two-photo or explicitly unlabeled capture, optional third image; group quantity with explicit shared inventory ID confirmation.
- Organization-specific ordinary-property categories from private JSON configuration.
- Branch campaigns: baseline, operator assignment, reconciliation, immutable closing report.
- Registry and exports include category, quantity, usage, condition and site ID; backward-compatible migrations.

## 0.9.0 (development) — queued recognition

- Persistent background photo analysis, fast single-screen review or deferred review.
- Four status labels, retry failed jobs and preserve original evidence.
- Exclude explicitly labeled credential lines from automated OCR output (best effort).

## 0.8.0 (development) — streamlined label capture

- Manufacturer, model and optional multiline description with conservative labeled OCR suggestions.
- Automatic analysis when the second photo arrives; inline edits and one save.
- Missing identity or duplicate observations can be saved for later review with original photos.
- Review is role-gated; SQLite/PostgreSQL metadata migrations retain old records.

## 0.7.0 (development) — custom model training workflow

- Dataset provenance, split leakage, bounding-box and class validation.
- Custom YOLOX ONNX manifest, integrity checks and inference contract.
- Kaggle training notebook and held-out COCO evaluation pipeline; no real-data benchmark claimed.

## 0.6.0 (development) — authenticated server candidate

- Local password hashes, revocable sessions, role scopes and LDAPS group mapping.
- Optional PostgreSQL registry and atomic photo evidence; integration tests against PostgreSQL.
- HTTPS reverse-proxy application factory and Compose lab configuration.
- Live AD and Docker lab deployment still require validation.

## 0.5.0 (development) — mobile capture prototype

- Two distinct photographs with browser camera and native camera/file fallback.
- Device detection and separate label OCR, followed by human confirmation.
- Configurable site geofences, conservative location matching and optional room links.
- Atomic observation history and original image evidence, with explicit duplicate confirmation.
- Local demo only; corporate identity, HTTPS and multi-user deployment remain future work.

## 0.4.0 — local web dashboard

- Local-only Flask inventory interface with image upload, YOLOX bounding boxes and OCR review.
- Persistent SQLite registry, explicit create/edit, search/filter, CSV and XLSX exports.
- Transactional initial CSV import, host/CSRF checks and security headers.
- Web API and optional real photo inference tests; browser smoke test.

## 0.3.0 — public version

- Optional CPU-based YOLOX-Tiny object detection for five IT-related COCO classes.
- Bounding boxes, confidence scores, tentative counts, overlap suppression.
- Optional image-level inventory OCR matching, with no automatic asset changes.
- Pinned external model, licensed public photo fixture, detector tests and documentation.

## 0.2.0 — public version

- Optional offline neural OCR with Tesseract LSTM.
- Inventory matching by asset ID and labeled manufacturer serial, with ambiguity reporting.
- Synthetic label fixture, vision documentation and real OCR integration tests.

## 0.1.0 — initial public version

- Offline Active Directory OU planning from CSV exports.
- Asset inventory snapshot comparison.
- Example inputs, bilingual documentation, tests, CI configuration and MIT license.
