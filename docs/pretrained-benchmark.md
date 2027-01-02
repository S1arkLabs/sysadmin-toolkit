# Experimental pretrained detector benchmark

Issue #5: test Grounding DINO Tiny before investing further in custom YOLOX
training. The model is also available as an opt-in local web pilot; it is not the production default and does not change OCR.

The upstream [model card](https://huggingface.co/IDEA-Research/grounding-dino-tiny)
declares Apache-2.0; the benchmark pins the repository revision
`a2bb814dd30d776dcf7e30523b00659f4f141c71` and verifies the published SHA-256
of the safetensors weights. No model weights are distributed here. Review
upstream model/data and dependency terms separately before redistributing.
Use a dedicated Python environment with PyTorch/torchvision versions compatible
with your hardware and Transformers 4.51–4.57.

## Download once on an internet-enabled, non-production machine

```sh
python -m pip install "transformers>=4.51,<5" "huggingface-hub>=0.30,<1" "safetensors>=0.5,<1" pillow pycocotools
python -c "from huggingface_hub import snapshot_download; snapshot_download('IDEA-Research/grounding-dino-tiny', revision='a2bb814dd30d776dcf7e30523b00659f4f141c71', local_dir='models/grounding-dino-tiny', allow_patterns=['*.json','*.txt','model.safetensors'])"
```

Install compatible PyTorch and torchvision separately using the official
PyTorch instructions. Copy the complete pinned local snapshot to the offline
inference host. Use a blocked-egress environment for workplace information;
offline library flags are defensive settings, not a network sandbox.
The script refuses missing or altered weight files, disables remote code and
only uses safetensors. It records hashes of the snapshot configuration files;
obtain those files from the exact pinned revision.

## Quick smoke

```sh
python training/benchmark_pretrained.py --model-dir models/grounding-dino-tiny --device cuda --smoke --output reports/dino-smoke.json
```

Use `--device cpu` without CUDA. Create the private reports directory first.
The smoke uses the existing CC0 workspace image (attribution in detection.md)
and all 12 supported prompts. The first sequential run on a Tesla T4
(Transformers 4.57.6, PyTorch 2.11.0+cu130) took 17.82 s for one image
including all twelve prompts, plus 60.00 s model loading. It returned 21
candidates, including keyboard and mouse (scores ~0.907 and ~0.906), but
assigned overlapping incorrect equipment types to the drawing tablet.
It measures execution and timing, not accuracy.

The new experimental default uses a single combined caption, exact token
offset alignment, mean phrase-token scores, one best class per query and
cross-class NMS. The report includes the top-two score gap (not calibrated).
Use `--strategy sequential` for the previous baseline; compare on the same
image and hardware. A second smoke on the same image and Tesla T4 (same model revision, weights
and library versions, commit `3442540`) completed in 7.01 s for detection and
46.95 s for cold model loading. It returned 6 candidates at the 0.25 cutoff
(mouse 0.863, keyboard 0.795, desk 0.539, cell_phone 0.562, laptop 0.537,
server 0.321), versus 21 with the sequential approach. The laptop and phone
boxes overlap the drawing tablet; the server candidate is also wrong. The
observed 2.54x faster single-image run is not a robust latency estimate or
accuracy claim: prompt scoring differs, there was no warm-up and only one
image was tested. The combined approach may suppress genuinely overlapping
objects or favor particular prompts. It needs real validation.
Never extrapolate from one image. No corporate data belongs in Kaggle or GitHub.

## Held-out-only feasibility benchmark (no custom model training)

When evaluating only the pretrained detector, collect and individually review
validation and test images first. Preserve upstream splits and full target
annotations. Export reviewed batches with the following explicit mode:

```sh
python scripts/merge_openimages_reviews.py --heldout-only --output private/heldout-review.csv private/approved-001.csv private/approved-002.csv
python scripts/import_openimages.py --heldout-only --source private/openimages --mapping private/mapping.json --review private/heldout-review.csv --output private/heldout-coco
python scripts/audit_inventory_duplicates.py --heldout-only private/heldout-coco --output private/heldout-duplicates.json
python training/benchmark_pretrained.py --heldout-only --model-dir models/grounding-dino-tiny --device cuda --dataset private/heldout-coco --split val --output reports/dino-val.json
```

If duplicate candidates exist, resolve them and pass `--duplicate-review` with
that exact dataset's review JSON. Freeze prompts and thresholds on validation
before the test run. The test corpus must contain no train split. This mode
cannot be used to train YOLOX or evaluate a YOLOX model bound to a complete
training dataset; when comparing the models, use the same full dataset and
hardware. The separate fingerprint prevents a two-split review from being
accepted for a later three-split corpus.

## Independent benchmark

Collect rights-reviewed, fully annotated photos and use the same frozen
COCO test split for both models (see training.md). Resolve cross-split duplicate
candidates before evaluation. The pretrained model may have seen public images
during pretraining, so do not claim pretraining-data independence unless verified.

```sh
python training/benchmark_pretrained.py --model-dir models/grounding-dino-tiny --device cpu --dataset private/coco --threshold .001 --operating-threshold .5 --output reports/dino-test.json
python training/evaluate.py --dataset private/coco --model private/inventory.onnx --manifest private/manifest.json --score .001 --operating-threshold .5 --output reports/yolox-test.json
```

Use `--duplicate-review private/duplicate-review.json` if review is required.
The custom YOLOX model must have been trained on the corresponding authorized
dataset with the exact manifest. Do not compare the synthetic YOLOX smoke score
with a real-image pretrained score. For an operating point, set the detection
threshold on validation data (`--split val`, with a separate output filename)
and freeze it before a separate test (`--split test`, the default). AP is
sensitive to score truncation; use the same low cutoff for comparison and
report per-class AP, false positives/abstentions at the operating point, and
latency on the same hardware. The pretrained runner reports per-class AP,
prediction count, median/p95 end-to-end inference time and model provenance.
It also records per-class TP/FP/FN using score-ordered one-to-one matching
at IoU 0.5 and a fixed `--operating-threshold` (default 0.5), plus images
with no detections at that threshold. These counts require complete annotations,
including negatives; do not treat unannotated objects as confirmed false positives.
Both runners report the same basic operating-point and latency fields.
An explicitly reviewed negative image contains none of the active target
classes, not merely zero upstream boxes. Report the negative sample size,
number of negative images producing at least one detection at the operating
threshold, and their ratio (null when no negatives are present). Negatives
must be judged against the exact dataset class list; a six-class experiment
does not measure false alerts against the full twelve-class taxonomy. The exported
YOLOX production runtime uses ONNX Runtime CPUExecutionProvider; run the
pretrained benchmark on CPU on the same host for an honest deployment comparison.
A GPU smoke is not comparable to the CPU runtime. The example thresholds are
illustrative, not tuned, and should be selected per model on validation data.
Scores are not calibrated and overlapping classes can be ambiguous. This experiment is not yet a
deployment recommendation; validate precision, latency and network isolation
before changing the default backend.

## Local web pilot (no training)

Install PyTorch and torchvision for your hardware first, then:

```sh
python -m pip install ".[web,labels,grounding]"
python -m sysadmin_toolkit web --grounding-model-dir models/grounding-dino-tiny --grounding-device cpu
```

Open http://127.0.0.1:8765/capture. Use `--grounding-device cuda` on a
compatible GPU. The existing background queue analyzes overview photos with
the same combined-caption inference as the benchmark and extracts label
fields with the existing Tesseract and ZXing pipeline. Review and confirm the
record before it enters the registry. IT label-only capture still works
without an overview photo. An unrecognized or ambiguous object requires
manual review. Scores are not calibrated accuracy probabilities; the default
0.5 operating threshold is provisional. The model stays loaded and inference
is serialized across the worker and dashboard. Model weights stay local;
no downloads are initiated by the application. This is a local pilot, not
a change to the Docker production backend or an accuracy claim.

### Reproduce the real web smoke on a local GPU

With the pinned snapshot and installed Tesseract English traineddata:

```sh
python scripts/smoke_grounding_web.py --model-dir models/grounding-dino-tiny --device cuda --output reports/dino-web-smoke.json
```

The runner uses only repository fixtures and an automatically removed
temporary SQLite database. It checks the dashboard response, overview queue,
manual review, synthetic label serial, evidence access, and persistence after
reopening the database. It measures load and individual request times, not
recognition accuracy or mobile-network latency. The output must be a new file.
