# Inventory Vision (offline OCR)

Inventory Vision uses Tesseract's LSTM neural OCR engine (OEM 1) to read
photographed asset labels. It does **not** classify arbitrary device photos,
detect logos, or identify models from their appearance. The tool proposes a
match to an existing inventory record; a person must confirm it.

## Install

Python 3.10+ and a local Tesseract 5 installation with English language data.
On Debian/Ubuntu, install the distribution packages:

```sh
sudo apt install tesseract-ocr tesseract-ocr-eng
```

On Windows or macOS, install Tesseract using the platform's trusted package
source or documented installation route; add its executable to PATH.
See [Tesseract installation documentation](https://tesseract-ocr.github.io/tessdoc/Installation.html).
Verify with `tesseract --version` and `tesseract --list-langs`.

For Cyrillic labels, install Russian traineddata (Debian/Ubuntu package
`tesseract-ocr-rus`) and use `--lang eng+rus`. Russian language recognition
was not tested in this development environment.

## Try it

```sh
python -m sysadmin_toolkit inventory-vision --image examples/synthetic-label.png --inventory examples/vision-inventory.csv
```

The example is an artificial label, not a photograph of real equipment.
A real Tesseract 5.5.0 run read its serial as DEMO123456 and proposed inventory
record PRN-001 even though OCR confused a zero and a letter O in the asset ID.

Take a close, straight, sharply focused photo of the label in good light.
Use PNG, JPEG, TIFF, BMP or WebP (support depends on the Tesseract/Leptonica
build), up to 20 MiB per file. One camera image per file is recommended.
No camera access or network connection is needed; image contents are processed
locally. Crop the label before use if unrelated information is visible.

Run multiple photos in one batch:

```sh
python -m sysadmin_toolkit inventory-vision --image label1.jpg --image label2.jpg --inventory private/inventory.csv --min-confidence 80 --output vision-report.json
```

Required inventory columns are asset_id, kind, name, location and address.
Optional serial_number enables a second matching signal. Use unique asset IDs
and record manufacturer serial numbers accurately. Duplicate serials are
treated as ambiguous, not silently mapped to one device.

## Reports

- match_candidate: exactly one existing asset ID matched by recognized ID or
  explicitly labeled serial; still needs manual review.
- ambiguous: multiple matching assets or conflicting signals.
- unmatched: text was detected, but no confident exact match exists.
- no_text: OCR found no words.

Reports include raw recognized text, a list of candidate IDs, labeled serial
candidates, and word-level confidence/coordinates for exact asset-ID matches.
Coordinates are left, top, width, height in image pixels. OCR confidence is an
engine score, not a calibrated probability. Set `--min-confidence` between 0
and 100 (default 80) and `--timeout` between 1 and 120 seconds per image.
No fuzzy character substitutions, arbitrary serial inference, or inventory
updates are performed. Bad images, unavailable OCR or invalid input fail the
command; a batch report is not written when an image fails.

## Privacy and limitations

Only use photos you are authorized to process. Keep source images and JSON
reports outside version control: they may contain real serial numbers,
hostnames, names and other private workplace data. OCR output can be wrong even
with a high score. Oblique, dirty, blurred, shiny or tiny labels need manual
review or another photograph. Do not rely on OCR for access or security decisions.

## Mobile label recognition (0.11 development)

The mobile and web label pipeline applies EXIF orientation, reduces the processing copy to at most 2400 pixels on each side, and runs Tesseract on the upright image. If explicit high-confidence identity evidence is insufficient, it tests the three other right-angle rotations and selects the best supported result. OCR boxes refer to the EXIF-upright source. Original evidence is unchanged. When the fallback considers alternate orientations, unambiguous missing identity fields may be supplemented from strongly labeled lines; conflicts are not merged. Mixed-orientation text, perspective distortion and real-world accuracy still require validation.

Install optional local barcode support with `python -m pip install ".[web,labels]"`. The server image includes ZXing. QR and linear codes are never followed or opened; only exact existing inventory/serial matches or corroboration of an explicit label field are returned. Arbitrary code contents (including URLs and Wi-Fi codes) are discarded, except for an unclassified count. Conflicting matches remain candidates for human review.

Multiple explicitly labeled MAC addresses are normalized to colon-separated uppercase form and stored separated by semicolons. Service Tag is an explicit serial candidate; Express Service Code and manufacturing date are descriptive fields, not alternative asset IDs. No public model lookup or network service is required. ONNX Runtime telemetry is explicitly disabled before inference session creation; deployment should also enforce network egress restrictions.

The tests use generated codes, fictional label text and the synthetic sample rotated at right angles. No corporate photographs or real serial/MAC data are included.

## Reproducible synthetic OCR benchmark (0.15 development)

Install Pillow (`python -m pip install ".[web]"`), local Tesseract with English
OCR data and DejaVu Sans (or pass `--font /path/to/font.ttf`). Run from the repository root:

```sh
mkdir -p reports
python training/benchmark_labels.py --output reports/ocr-run.json
```

Use `--smoke` for a smaller subset; choose a fresh report filename on each run.
Images are generated in a temporary directory, using fictional identifiers and
locally administered MAC addresses. No image downloads or corporate data are
needed. The report records engine/font versions and image hashes, per-field and
per-condition scores, review and secret-marker checks, median and p95 latency.
An exact score is based on normalized case/whitespace and set equality for lists;
missing, partial, incorrect and unexpected values are counted separately.

A development run on Tesseract 5.5.0 (English, no optional barcode decoder) used
33 images, six fields per image, 149 expected-present values and 49 expected-empty
values. Identical generated images were used before and after the deskew change:

| Metric | Before | After |
| --- | ---: | ---: |
| Exact expected-present fields | 127/149 (85.2%) | 146/149 (98.0%) |
| Expected-present fields on skewed images | 1/20 | 20/20 |
| Abstentions | 22 | 3 |
| Correct empty fields | 49/49 | 49/49 |
| Wrong / unexpected / processing error | 0 / 0 / 0 | 0 / 0 / 0 |
| Observed synthetic secret leaks / unsafe conflicting serial suggestion / missing review flag | 0 / 0 / 0 | 0 / 0 / 0 |
| Approximate median / p95 latency (seconds) | 0.346 / 1.685 | 0.590 / 3.004 |

Dataset SHA-256: `9ed26bd7740a9dcf64b3d286828413b7dcbb2aa60d295c592516bba4272f06a1`.
Font SHA-256: `57f73e11f51999432bf7ab22ce55b6f945d5eca1bf824404cfa9ec2e3718c84e`.
Timing varies by machine and load and is not an SLA. The same development set
was used to tune the deskew fallback; this is not an independent accuracy test.
The bounded fallback estimates small in-plane rotations and tries at most two
extra OCR calls when orthogonal evidence is weak; it accepts improved explicit
label evidence and maps boxes back to the upright image. Mixed orientations,
severe perspective, Russian text, physical tablets and independent licensed
images still need validation. This benchmark does not train a detector or
measure object detection AP. Keep real photos and reports private.

## Russian and mixed-language labels (0.16 development)

Install `tesseract-ocr-rus` alongside the English data; configure the web server
with `--ocr-lang eng+rus` or `INVENTORY_OCR_LANG=eng+rus`. The dashboard
selector and mobile worker honor the configured language.

Russian label markers include `Инв. №`, `Инвентарный номер`, `Зав. №`,
`Сер. №`, `Заводской номер`, `Серийный номер` and `MAC-адрес`. Leading zeros
are preserved. Serial numbers may contain Cyrillic and Latin characters,
without lookalike substitution; they remain reviewable suggestions. Inventory
asset IDs remain restricted to the existing ASCII/digit registry format;
Cyrillic-only inventory IDs are not proposed as new keys. A bare `№` is not
interpreted as a serial or inventory number. Russian credential-label lines
are excluded on a best-effort basis, not guaranteed redaction of original photos.

Generate a separate set of fictional Russian and mixed-language labels:

```sh
mkdir -p reports
python training/benchmark_labels.py --dataset ru --lang eng+rus --output reports/ru-ocr.json
```

The full Russian set has 31 generated images; `--smoke` uses 11. The English
set and its image hashes are unchanged. GitHub Actions installs Russian OCR
data and DejaVu Sans, runs an actual bilingual OCR regression test and the
smoke benchmark. A missing configured language fails the benchmark before any
report is generated. This is synthetic validation, not a measured real-world
recognition rate. Production Russian labels and physical tablets remain pending.
