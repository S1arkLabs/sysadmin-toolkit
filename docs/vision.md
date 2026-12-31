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
