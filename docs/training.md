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

## Candidate acquisition from Open Images V7

[Open Images V7](https://storage.googleapis.com/openimages/web/download_v7.html)
provides normalized object boxes, class MIDs and image metadata. The
[upstream project](https://github.com/openimages/dataset) describes annotation
licensing and warns users to verify individual image rights. A license column
alone is not approval. Use the official class description CSV to check exact
class meanings. Start with furniture, laptops and peripherals where exact
matching categories exist; do not map a television to a monitor, or generic
computer equipment to a server, NAS or network device without verified labels.
Such specialized classes will need separate authorized data. Preserve upstream
train/validation/test splits and do not silently relabel annotations.

Download only the metadata/box CSV files and selected images via the documented
upstream download method, in a permitted network environment. The importer
never downloads or activates a network connection. Place original-format
metadata and box CSVs under a private source directory:

```text
private/openimages/
  train/       metadata.csv, boxes.csv, images/<ImageID>.jpg
  validation/  metadata.csv, boxes.csv, images/<ImageID>.jpg
  test/        metadata.csv, boxes.csv, images/<ImageID>.jpg
```

Create `private/mapping.json` as a JSON object mapping exact upstream box class
MIDs (for example the `/m/...` identifier in class descriptions) to distinct
Toolkit class names listed above. Verify the class mapping before use. Do not
use guessed MIDs. For a first furniture/peripheral subset, download the official
V7 **Boxable class names** CSV and resolve exact names without guessing IDs:

```sh
python scripts/make_openimages_mapping.py --classes-csv private/boxable-classes.csv \
  --classes chair desk laptop monitor keyboard mouse --output private/mapping.json
```

The resolver fails if an exact class is missing or ambiguous. Generate a
reproducible candidate list using the CSVs alone:

```sh
python scripts/shortlist_openimages.py --source private/openimages \
  --mapping private/mapping.json --per-class 100 --output private/candidates.csv
```

For a small held-out feasibility review, add `--splits val test` to avoid
downloading the much larger training metadata. The shortlist still marks
every candidate unapproved. The importer can explicitly export a val/test-only
benchmark with `--heldout-only`; the default importer and trainer still require
all three independently reviewed splits. Preserve the upstream split assignment.

The limit is per target class per split before union; multi-class candidates
can overlap. This is a deterministic shortlist for review, not a random
statistical sample or a guarantee of balance. All rows start with `approved=no`.
Download the candidate JPEGs to the corresponding split, with the original
Open Images coordinate orientation (no crop, resize, or EXIF rotation that
would invalidate boxes). Review **each** source page/license, privacy, physical
object identity, image/box alignment, and completeness of all selected labels.
Exclude people, sensitive labels, depictions and ambiguous items. Remove
unapproved rows entirely and fill `source_group` with a conservative physical
object/photo-session grouping, `sha256` with the reviewed JPEG's SHA-256, and
`approved=yes` only for actually reviewed rows. Keep `license_id` consistent
with individually verified source rights. Preserve attribution and license
notices; the source CSV is not independent rights verification. The tool
refuses inconsistent metadata and target group/depiction/inside boxes rather
than dropping them. It does not check near-duplicates or prove a review was
performed; those are curator responsibilities.

### Reviewed negative examples

The default shortlist selects positives only. To add negatives, independently
select licensed candidate IDs in their original splits, copy the corresponding
official metadata and JPEGs, and explicitly mark their unapproved shortlist rows
with `negative=yes` (all positive rows use `negative=no`; old CSVs without
this column stay positive-only). The split's upstream boxes CSV must be
available; a negative candidate with any mapped target annotation is rejected.
Absence of upstream boxes alone is **not** evidence of absence. Inspect the
entire original for every mapped target class, source/license and privacy;
the review packet shows a distinct confirmation for negatives, with the full
active class list. Approved negative CSV rows must include `negative_classes`
(the exact sorted class names separated by semicolons). Changing the mapping
requires a new negative review.
The converter writes `negative_reviewed: true` only for explicit approved
negatives; COCO validation rejects unmarked zero-annotation images and
contradictory markers. Each split still needs positive examples of all classes.
Manually assembled COCO datasets follow the same marker contract.

### Standalone inventory taxonomy

Review objects as separate physical assets, not arbitrary image regions.
Integrated laptop keyboards/screens are part of the laptop, not separately
counted keyboard/monitor assets. A chest of drawers is not a desk. Reject an
unmodified upstream annotation that conflicts with these definitions; do not
silently remove an annotation. A separately re-annotated corpus must retain
provenance and undergo a new full review.

### Optional offline visual review

After downloading candidate JPEGs, generate a private HTML packet with previews,
target boxes, exact source metadata and original-byte hashes. Open the HTML
locally in a browser; no server or network request is required for the review
UI itself. Follow the source link separately to verify rights, inspect the full
original file for privacy and completeness, and assign conservative object/session
groups. The packet never approves a candidate by default. Its previews are
resized and are not sufficient for inspecting fine details.

```sh
python scripts/prepare_openimages_review.py --source private/openimages \
  --shortlist private/candidates.csv --mapping private/mapping.json \
  --output private/review-001.html --offset 0 --limit 100
```

Export approved rows and the review log before closing the tab (review state is
not persistent). The log includes pending/rejected decisions, exact image
hashes, and rejection reasons. It is not accepted as an approval CSV. New UI
approvals require a verified source/license evidence URL; older CSVs without
that field remain accepted for compatibility. The importer retains provided
evidence in COCO attribution. A URL is a record of the review, not automated
verification that the license is valid.
Repeat with offset 100, etc. Rename exported batches to unique names. Merge
the approved CSVs when all splits have been reviewed:

```sh
python scripts/merge_openimages_reviews.py --output private/review.csv \
  private/approved-001.csv private/approved-002.csv
```

The merge rejects duplicate IDs, unapproved records and source groups crossing
splits. The importer independently rechecks source metadata, hashes and boxes.
Keep HTML packets private because they contain embedded imagery and local paths.
These tools aid review, not proof of rights or annotation quality.

Save the resulting review CSV in the private directory and run:

```sh
python scripts/import_openimages.py --source private/openimages \
  --mapping private/mapping.json --review private/review.csv \
  --output private/inventory-coco
python scripts/validate_inventory_dataset.py private/inventory-coco
```

The converter copies reviewed JPEG bytes unchanged, converts normalized boxes
to the COCO pixel format, writes per-image attribution and audit files, and
requires class coverage in all three splits. On failed validation it does not
publish an output directory. Review data, candidate URLs, images and weights
remain private. It has been exercised on generated fixtures, not a downloaded
Open Images corpus. Dataset selection, actual rights review, GPU training and
independent evaluation are still required.

## Cross-split similarity preflight (0.18 development)

Exact byte duplicates and source group leakage are already rejected by the
COCO validator. An additional local check looks for resized/recompressed or
visually similar images across splits using 64-bit grayscale difference hashes.
A Hamming distance of at most four is a candidate for review, not proof of
same identity. Crops, rotations, different viewpoints and lookalike devices may
be missed or overflagged; maintain conservative physical-device group IDs.
The screen is bounded (default two million candidate comparisons and 5,000
pairs); if incomplete, the training runner refuses to start.

```sh
python scripts/audit_inventory_duplicates.py private/inventory-coco \
  --output private/duplicate-audit.json
```

Keep the report private. If pairs describe the same physical asset/source photo,
remove or regroup them and rerun dataset validation and the scan. For pairs
that genuinely depict independent assets, document every decision in a private
JSON file with the exact report dataset SHA-256, e.g.:

```json
{
  "schema": 1,
  "dataset_sha256": "COPY_FROM_REPORT",
  "distinct": [{"id": "COPY_PAIR_ID_FROM_REPORT", "reason": "Verified separate source photos and physical objects"}]
}
```

Pass `--duplicate-review private/duplicate-review.json` to the trainer, or set
`DUPLICATE_REVIEW` in the Kaggle notebook. The trainer recomputes the scan;
stale/incomplete reviews and scans are rejected before creating an output
directory. When no candidates exist, no review is needed. If limits are hit,
reduce collision-heavy inputs or use explicitly increased limits in both the
CLI and trainer (`--duplicate-max-comparisons`, `--duplicate-max-pairs`).
The audit and review are saved with the private training outputs. This is a
leakage screening tool, not a guarantee of independent real-world examples.

## Kaggle training

Import [the notebook](../training/kaggle_inventory.ipynb) into Kaggle Notebooks,
attach the authorized dataset and enable GPU acceleration. Set the actual path.
The notebook uses a pinned upstream YOLOX source revision
`6ddff4824372906469a7fae2dc3206c7aa4bbaee`, and the custom experiment config.
Review dependencies and trusted sources before enabling internet access.
Use the notebook with the current reviewed Toolkit source, not a mutable
unknown fork. The Kaggle account, GPU and data are external prerequisites;
a private Kaggle GPU preflight ran successfully on two Tesla T4 devices. A private synthetic GPU run completed three epochs on one T4 with AP=0; it stopped before export because no validation-best checkpoint existed. Real-data training remains pending.

For manual GPU training, use the same pinned upstream revision, install its
package and required dependencies (install the reviewed YOLOX checkout with `pip install --no-build-isolation --no-deps -e /path/to/YOLOX` after installing its dependencies), then run:

```sh
python training/kaggle_train.py --dataset /path/to/dataset \
  --yolox /path/to/pinned/YOLOX --output /new/path/to/outputs
```

The training code uses YOLOX Tiny architecture, validation checkpoint
selection, explicit seed, ONNX export via the public PyTorch API without decoding inside the graph and
test evaluation using the exact Toolkit CPU runtime. The exporter checks the graph and forbids external tensor sidecars before generating its single-file integrity manifest. The output folder may
contain large checkpoint files; keep them private until their data and license
terms have been reviewed. The evaluation reports COCO mAP50–95, AP50, AP75 and
per-class AP, not a promise of performance. Compare against a separately
curated realistic test set before any deployment.

## Synthetic end-to-end smoke fixture

The offline generator creates 40 original, simplified monitor/chair illustrations
(24 train, 8 validation, 8 test), with exact bounding boxes and fictional
provenance. No photo download, external data or corporate imagery is used.
The fixture is deterministic for the default seed and passes the same dataset
and duplicate-screening checks as other inputs.

```sh
python training/make_smoke_dataset.py private/smoke-coco
python training/kaggle_train.py --dataset private/smoke-coco \
  --yolox /path/to/pinned/YOLOX --output private/smoke-results \
  --epochs 3 --batch-size 4 --synthetic-smoke
```

The trainer requires the explicit synthetic flag for marked synthetic data,
and rejects the flag for real data. The exported manifest and evaluation
metrics identify the smoke test; the ordinary inference runtime rejects such
models, while the held-out evaluator can test their output contract. This
guard is not a signature or protection against deliberate manifest forgery.
If validation does not produce a best checkpoint, the smoke runner can export the final epoch for pipeline testing only. Real training still requires a validation-selected checkpoint. The manifest records the exported checkpoint filename. Keep smoke weights private. **Smoke metrics are not real-world accuracy**.
A completed training epoch alone does not establish a successful end-to-end run; export and held-out evaluation must also succeed.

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
