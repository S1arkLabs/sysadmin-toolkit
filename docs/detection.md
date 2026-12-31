# Inventory Detect — YOLOX-Tiny

Detect IT equipment in a local photo using a real neural object detector on CPU.
The original YOLOX project is developed by Megvii and has Apache-2.0 licensed
source code. The Toolkit contains independent integration code, not copied
YOLOX source or bundled third-party model weights.

## Installation

The CLI core remains dependency-free. Install the optional detection extras:

```sh
python -m pip install ".[detection]"
```

Download the official YOLOX-Tiny ONNX model from the upstream project:
[YOLOX official model download](https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx)
([upstream inference guide](https://github.com/Megvii-BaseDetection/YOLOX/tree/main/demo/ONNXRuntime)).

Save it locally, for example as `models/yolox_tiny.onnx`. The current integration
is pinned to the tested model and verifies both its byte size and SHA-256 before
loading. No model is downloaded at runtime. Model weights are not redistributed
by the Toolkit; review upstream model/data terms independently before distributing
weights in other products.

Expected file size: 20,219,662 bytes.
SHA-256: `427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7`.

## Run the demo

```sh
python -m sysadmin_toolkit inventory-detect --model models/yolox_tiny.onnx --image examples/workspace-cc0.jpg
```

The included CC0 photo shows a keyboard, mouse, and drawing tablet. On the
development environment (Linux / Python 3.12 / ONNX Runtime 1.32.0), the pinned
model detected the mouse (score 0.9249) and keyboard (0.8639), one each, at the
default threshold of 0.5. The drawing tablet is not part of the supported classes.
Scores are model confidence scores, not calibrated probabilities or population
accuracy. The test only demonstrates inference on one fixture.

You can repeat `--image` for several photos and save the report with `--output`:

```sh
python -m sysadmin_toolkit inventory-detect --model models/yolox_tiny.onnx --image room.jpg --image desk.jpg --min-confidence 0.5 --output detected.json
```

Optional label OCR at image level: add `--inventory private/inventory.csv`
and, if needed, `--ocr-lang eng+rus` (installed Tesseract and traineddata are
required). This returns the existing inventory-vision report alongside the
detections. It **does not** assign a serial number to a specific bounding box
when multiple devices appear.

## Supported classes

| COCO class | Output kind |
| --- | --- |
| laptop | laptop |
| tv | display_candidate |
| mouse | mouse |
| keyboard | keyboard |
| cell phone | cell_phone |

The standard COCO weights contain no dedicated printer, tower PC, switch,
router, server, thin-client or desk-phone classes. Those need an IT-specific
labeled dataset, training and validation. A display candidate can also be a
television or a false positive; do not automatically count it as a monitor.

## Output and limitations

For each photo, output contains detected classes, confidence, a bounding box
(left, top, right, bottom) in EXIF-oriented source pixel coordinates, tentative
counts per kind, and review status. Overlapping competing labels are reduced
with class-agnostic non-maximum suppression (IoU 0.45); distinct overlapping
objects can still be suppressed. No cross-photo deduplication is performed.
The report never creates or deletes inventory assets.

The model has real failure cases: on a second public photo, it correctly found
a laptop and phone but also mistook a lampshade for a display even at a
confidence score above 0.8. This is why every detection and count requires
review. That separate test photo is not distributed in the repository:
[Laptop on a desk](https://commons.wikimedia.org/wiki/File:Laptop_on_a_desk.jpg)
by Radek Grzybowski (CC0).

Use authorized local photos, no more than 20 MiB and 40 million pixels.
The detector runs locally, without GPU or paid APIs; no photos are uploaded.
Keep real photos and reports private. Results are not a replacement for a
count or inventory verification.

## Tests

```sh
python -m unittest discover -s tests -v
```

The standard tests exercise decoding, box scaling, confidence filtering,
overlap removal and image preprocessing when optional dependencies are installed.
The real-model integration test needs the separately downloaded model.
On Linux/macOS:

```sh
SYSADMIN_YOLOX_MODEL=models/yolox_tiny.onnx python -m unittest discover -s tests -v
```

On PowerShell:

```powershell
$env:SYSADMIN_YOLOX_MODEL = "models/yolox_tiny.onnx"
python -m unittest discover -s tests -v
```

The model integration test skips when the model path or optional dependencies
are absent. CI installs optional packages for the detector unit tests; it does
not automatically fetch the weights.

## Sample photo attribution

`examples/workspace-cc0.jpg` is an unmodified copy of
[Minimalistic workspace with tablet.jpg](https://commons.wikimedia.org/wiki/File:Minimalistic_workspace_with_tablet.jpg),
by Spnq, 10 October 2024, released under
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).
The photo is separate from the Toolkit's MIT-licensed source.
