# Inventory-specific model training (Kaggle)

The default pinned detector remains supported. The custom model path uses a
fixed 416x416 YOLOX raw output contract and a separately generated manifest.
The pipeline is ready for an authorized labeled dataset; **no inventory model
has been trained or benchmarked on real data by this repository yet**. The
included tests use synthetic contract fixtures, not a trained neural network.
Do not report their accuracy as model quality.

## Dataset contract

Organize COCO-format annotations into `annotations/instances_train2017.json`,
`instances_val2017.json`, and `instances_test2017.json`, with the corresponding
image folders `train2017`, `val2017`, `test2017`. In each JSON, use the same
class list and IDs starting at 1. Supported class names include computer,
laptop, monitor, printer, thin-client, server, network, cell_phone, keyboard,
mouse, desk and chair. Select only classes for which enough relevant,
independently labeled examples exist.

Each image must declare additional provenance fields, e.g.:

```json
{
  "id": 1,
  "file_name": "sample.jpg",
  "width": 640,
  "height": 480,
  "license_id": "CC-BY-4.0",
  "creator": "Actual creator",
  "source_url": "Actual source URL",
  "source_group": "physical-device-or-photo-session-id"
}
```

These declarations must be verified by the dataset curator, not guessed.
The validator checks presence and an allowlist (CC0, CC-BY 2.0/3.0/4.0,
or documented own authorization), but cannot establish actual permission.
Include attribution and applicable license notices in the dataset.
Do not include corporate images, identifying labels, employees, locations,
credentials or other personal/private data. Do not collect or redistribute
images without permission. Group all images of the same physical asset or
related source session in one split to prevent leakage. Exact image duplicates
are rejected; curators must also look for near-duplicates and incomplete
annotations. Normalize EXIF orientation before labeling.

```sh
python -m pip install ".[detection,training-test]"
python scripts/validate_inventory_dataset.py /path/to/authorized-coco-dataset
```

The audit validates class coverage in every split, paths, dimensions, boxes,
provenance and duplicate hashes/groups. Its fingerprint is tied to annotation
bytes and image bytes. It does not assert dataset balance, labeling quality
or enough examples to generalize.

## Kaggle training

Import [the notebook](../training/kaggle_inventory.ipynb) into Kaggle Notebooks,
attach the authorized dataset and enable GPU acceleration. Set the actual path.
The notebook uses a pinned upstream YOLOX source revision
`6ddff4824372906469a7fae2dc3206c7aa4bbaee`, and the custom experiment config.
Review dependencies and trusted sources before enabling internet access.
Use the notebook with the current reviewed Toolkit source, not a mutable
unknown fork. The Kaggle account, GPU and data are external prerequisites;
the notebook has not been run on Kaggle yet.

For manual GPU training, use the same pinned upstream revision, install its
package and required dependencies, then run:

```sh
python training/kaggle_train.py --dataset /path/to/dataset \
  --yolox /path/to/pinned/YOLOX --output /new/path/to/outputs
```

The training code uses YOLOX Tiny architecture, validation checkpoint
selection, explicit seed, ONNX export without decoding inside the graph and
test evaluation using the exact Toolkit CPU runtime. The output folder may
contain large checkpoint files; keep them private until their data and license
terms have been reviewed. The evaluation reports COCO mAP50–95, AP50, AP75 and
per-class AP, not a promise of performance. Compare against a separately
curated realistic test set before any deployment.

## Deploy an approved trained model

```sh
python -m sysadmin_toolkit inventory-detect --model private/models/inventory.onnx \
  --model-manifest private/models/manifest.json --image examples/workspace-cc0.jpg

python -m sysadmin_toolkit web --model private/models/inventory.onnx \
  --model-manifest private/models/manifest.json
```

For the Compose lab mount the approved ONNX and manifest under private/models
and configure INVENTORY_MODEL and INVENTORY_MODEL_MANIFEST container paths.
A hash manifest verifies integrity, not origin or safety. Only load models
from a trusted training pipeline; do not treat an untrusted ONNX and its
self-declared hash as verified provenance. No custom weights are redistributed.
