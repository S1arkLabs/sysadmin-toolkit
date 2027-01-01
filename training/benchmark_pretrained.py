"""Experimental, local-only benchmark of a pinned pretrained inventory detector."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.dataset import validate_dataset
from sysadmin_toolkit.detection import intersection_over_union
from sysadmin_toolkit.duplicate_audit import scan, verify_review
from sysadmin_toolkit.model_manifest import sha256_file

MODEL_ID = "IDEA-Research/grounding-dino-tiny"
REVISION = "a2bb814dd30d776dcf7e30523b00659f4f141c71"
WEIGHTS_SHA256 = "1a2412ef99bd74bcd3c2a246fa1e48581f8889a1300c9051974741314fc042f3"
PROMPTS = {
    "computer": "desktop computer tower.", "laptop": "laptop computer.",
    "monitor": "computer monitor.", "printer": "printer.",
    "thin-client": "thin client computer.", "server": "rack server.",
    "network": "network switch or router.", "cell_phone": "mobile phone.",
    "keyboard": "computer keyboard.", "mouse": "computer mouse.",
    "desk": "office desk.", "chair": "chair.",
}
FILES = ("config.json", "model.safetensors", "preprocessor_config.json",
         "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json",
         "added_tokens.json", "vocab.txt")


def prompt_spans(classes):
    """Build a single caption and exact character ranges, excluding punctuation."""
    if not classes or len(set(classes)) != len(classes) or any(k not in PROMPTS for k in classes):
        raise InputError("Expected distinct supported classes")
    parts, spans, cursor = [], {}, 0
    for kind in classes:
        phrase = PROMPTS[kind]
        spans[kind] = (cursor, cursor + len(phrase)-1)
        parts.append(phrase)
        cursor += len(phrase)+1
    return " ".join(parts), spans


def token_spans(offsets, spans):
    """Map strictly interior non-special tokens to their named phrase."""
    result = {}
    for kind, (start, end) in spans.items():
        indexes = [i for i, (left,right) in enumerate(offsets)
                   if start <= left < right <= end]
        if not indexes:
            raise InputError("Caption phrase has no aligned tokens")
        result[kind] = indexes
    return result


def choose_labels(scores, classes):
    """One best label per query; report score margin, not calibrated confidence."""
    if not classes or any(len(row) != len(classes) for row in scores):
        raise InputError("Invalid class score matrix")
    result = []
    for row in scores:
        if not all(math.isfinite(x) and 0 <= x <= 1 for x in row):
            result.append(None)
            continue
        order = sorted(range(len(row)), key=lambda i: -row[i])
        i = order[0]
        margin = row[i]-row[order[1]] if len(order)>1 else None
        result.append((classes[i], row[i], margin))
    return result


def decode(boxes, scores, width, height, *, threshold):
    """Normalized center-format boxes to clipped pixels, same-class NMS."""
    if not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise InputError("Invalid detection threshold")
    if len(boxes) != len(scores) or min(width, height) <= 0:
        raise InputError("Invalid detector output")
    candidates = []
    for box, score in zip(boxes, scores):
        if len(box) != 4 or not all(math.isfinite(x) for x in (*box, score)):
            continue
        if not threshold <= score <= 1:
            continue
        cx, cy, w, h = box
        if min(w, h) <= 0:
            continue
        a = [max(0., min(width, (cx-w/2)*width)),
             max(0., min(height, (cy-h/2)*height)),
             max(0., min(width, (cx+w/2)*width)),
             max(0., min(height, (cy+h/2)*height))]
        if a[2] > a[0] and a[3] > a[1]:
            candidates.append({"box": a, "score": float(score)})
    kept = []
    for item in sorted(candidates, key=lambda x: -x["score"]):
        if all(intersection_over_union(item["box"], p["box"]) <= .45 for p in kept):
            kept.append(item)
        if len(kept) == 100:
            break
    return kept


class GroundingDetector:
    def __init__(self, directory, device, strategy="combined"):
        if strategy not in ("combined", "sequential"):
            raise InputError("Invalid prompt strategy")
        self.strategy = strategy
        directory = Path(directory).resolve(strict=True)
        for file in FILES:
            if not (directory / file).is_file():
                raise InputError(f"Missing pinned snapshot file: {file}")
        if sha256_file(directory / "model.safetensors") != WEIGHTS_SHA256:
            raise InputError("Pretrained weights SHA-256 mismatch")
        if device not in ("cpu", "cuda"):
            raise InputError("Use cpu or cuda")
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HUB_DISABLE_TELEMETRY="1")
        import torch
        import transformers
        from transformers import AutoProcessor, AutoModelForZeroShotObjectDetection
        self.torch, self.device = torch, device
        if device == "cuda" and not torch.cuda.is_available():
            raise InputError("CUDA unavailable")
        self.processor = AutoProcessor.from_pretrained(str(directory), local_files_only=True,
                                                       trust_remote_code=False)
        self.model = AutoModelForZeroShotObjectDetection.from_pretrained(
            str(directory), local_files_only=True, trust_remote_code=False,
            use_safetensors=True).to(device).eval()
        self.provenance = {"model": MODEL_ID, "revision": REVISION,
                           "weights_sha256": WEIGHTS_SHA256,
                           "snapshot_sha256": {f: sha256_file(directory/f)
                                               for f in FILES if f != "model.safetensors"},
                           "transformers": transformers.__version__, "torch": str(torch.__version__),
                           "device": device, "strategy": strategy,
                           "hardware": torch.cuda.get_device_name(0) if device == "cuda" else "CPU"}

    def detect(self, path, classes, threshold):
        from PIL import Image, ImageOps
        path = Path(path)
        if not 0 < path.stat().st_size <= 20*1024*1024:
            raise InputError("Invalid image file size")
        with Image.open(path) as source:
            if source.width * source.height > 40_000_000:
                raise InputError("Image too large")
            image = ImageOps.exif_transpose(source).convert("RGB")
        if self.strategy == "combined":
            return self.detect_combined(image, classes, threshold)
        result = []
        # One prompt per class avoids fuzzy mapping of decoded text labels.
        # This is deliberately a conservative benchmark, not an optimized runtime.
        for kind in classes:
            inputs = self.processor(images=image, text=PROMPTS[kind], return_tensors="pt").to(self.device)
            with self.torch.inference_mode():
                outputs = self.model(**inputs)
                scores = outputs.logits[0].sigmoid().amax(dim=-1).cpu().tolist()
                boxes = outputs.pred_boxes[0].cpu().tolist()
            for item in decode(boxes, scores, *image.size, threshold=threshold):
                result.append({**item, "kind": kind})
        return result


    def detect_combined(self, image, classes, threshold):
        caption, spans = prompt_spans(classes)
        # Re-tokenize with offsets and require exact ID equality with the processor.
        tokens = self.processor.tokenizer(caption, return_offsets_mapping=True, return_tensors="pt")
        inputs = self.processor(images=image, text=caption, return_tensors="pt")
        if not self.torch.equal(tokens["input_ids"], inputs["input_ids"]):
            raise InputError("Processor and tokenizer caption IDs differ")
        indexes = token_spans(tokens["offset_mapping"][0].tolist(), spans)
        inputs = inputs.to(self.device)
        with self.torch.inference_mode():
            output = self.model(**inputs)
            probabilities = output.logits[0].sigmoid()
            if max(i for ids in indexes.values() for i in ids) >= probabilities.shape[-1]:
                raise InputError("Caption tokens exceed model output")
            # Mean of phrase tokens avoids a single generic word dominating.
            matrix = self.torch.stack([probabilities[:, indexes[k]].mean(dim=1)
                                       for k in classes], dim=1).cpu().tolist()
            boxes = output.pred_boxes[0].cpu().tolist()
        labels = choose_labels(matrix, classes)
        candidates = []
        for box, label in zip(boxes, labels):
            if label is None:
                continue
            kind, score, margin = label
            for item in decode([box], [score], *image.size, threshold=threshold):
                candidates.append({**item, "kind": kind, "score_margin": margin})
        # Cross-category NMS for mutually exclusive asset types. Real overlapping
        # objects may be suppressed; this is evaluated, not assumed correct.
        kept = []
        for item in sorted(candidates, key=lambda x: -x["score"]):
            if all(intersection_over_union(item["box"], p["box"]) <= .45 for p in kept):
                kept.append(item)
            if len(kept) == 100:
                break
        return kept


def operating_counts(ground_truth, predictions, classes, threshold):
    """Greedy score-ordered one-to-one class/IoU=.5 matching, including misses."""
    result = {k: {"tp": 0, "fp": 0, "fn": 0} for k in classes}
    for kind in classes:
        remaining = [g["box"] for g in ground_truth if g["kind"] == kind]
        selected = sorted((p for p in predictions if p["kind"] == kind and p["score"] >= threshold),
                          key=lambda p: -p["score"])
        for prediction in selected:
            overlaps = [intersection_over_union(prediction["box"], box) for box in remaining]
            if overlaps and max(overlaps) >= .5:
                result[kind]["tp"] += 1
                remaining.pop(overlaps.index(max(overlaps)))
            else:
                result[kind]["fp"] += 1
        result[kind]["fn"] = len(remaining)
    return result


def timings(samples):
    ordered = sorted(samples)
    return {"median_seconds": statistics.median(ordered),
            "p95_seconds": ordered[math.ceil(.95*len(ordered))-1]}


def evaluate(dataset, detector, *, threshold=.25, operating_threshold=.5, duplicate_review=None, synthetic_smoke=False, split="test", heldout_only=False):
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval
    if split not in ("val", "test"):
        raise InputError("Only validation or test split can be evaluated")
    root = Path(dataset)
    audit = validate_dataset(root, heldout_only=heldout_only)
    if audit["synthetic"] != synthetic_smoke:
        raise InputError("Synthetic datasets must be explicitly opted in")
    report = scan(root, heldout_only=heldout_only)
    if report["dataset_sha256"] != audit["dataset_sha256"]:
        raise InputError("Dataset changed during review")
    verify_review(report, duplicate_review)
    classes = audit["classes"]
    coco = COCO(str(root/f"annotations/instances_{split}2017.json"))
    if not 0 < threshold <= operating_threshold <= 1:
        raise InputError("Operating threshold must be at least the minimum score")
    predictions, seconds = [], []
    counts = {k: {"tp": 0, "fp": 0, "fn": 0} for k in classes}
    abstained_images = 0
    negative_images = negative_alerts = 0
    for image_id in coco.getImgIds():
        item = coco.loadImgs([image_id])[0]
        start = time.perf_counter()
        detections = detector.detect(root/f"{split}2017"/item["file_name"], classes, threshold)
        seconds.append(time.perf_counter()-start)
        truth = []
        for ann in coco.loadAnns(coco.getAnnIds(imgIds=[image_id])):
            x,y,w,h = ann["bbox"]
            truth.append({"kind": classes[ann["category_id"]-1], "box": [x,y,x+w,y+h]})
        for kind, values in operating_counts(truth, detections, classes, operating_threshold).items():
            for key, value in values.items():
                counts[kind][key] += value
        has_detection = any(d["score"] >= operating_threshold for d in detections)
        abstained_images += not has_detection
        if not truth:
            negative_images += 1
            negative_alerts += has_detection
        for det in detections:
            x,y,r,b = det["box"]
            predictions.append({"image_id": image_id, "category_id": classes.index(det["kind"])+1,
                                "bbox": [x,y,r-x,b-y], "score": det["score"]})
    if validate_dataset(root, heldout_only=heldout_only)["dataset_sha256"] != audit["dataset_sha256"]:
        raise InputError("Dataset changed during evaluation")
    if predictions:
        result = coco.loadRes(predictions)
    else:
        result = COCO()
        result.dataset = {"images": coco.dataset["images"], "categories": coco.dataset["categories"],
                          "annotations": []}
        result.createIndex()
    evaluator = COCOeval(coco, result, "bbox")
    evaluator.evaluate(); evaluator.accumulate(); evaluator.summarize()
    per_class = {}
    for i, name in enumerate(classes):
        values = evaluator.eval["precision"][:,:,i,0,-1]
        valid = values[values >= 0]
        per_class[name] = float(valid.mean()) if valid.size else None
    return {**detector.provenance, **timings(seconds), "dataset_sha256": audit["dataset_sha256"],
            "classes": classes, "prompts": {k:PROMPTS[k] for k in classes},
            "split": split, "heldout_only": heldout_only, "evaluated_images": len(seconds),
            "test_images": len(seconds) if split == "test" else None, "predictions": len(predictions), "minimum_score": threshold,
            "mAP_50_95": float(evaluator.stats[0]), "mAP_50": float(evaluator.stats[1]),
            "mAP_75": float(evaluator.stats[2]), "class_mAP_50_95": per_class,
            "operating_threshold": operating_threshold, "operating_counts_iou50": counts,
            "no_detection_images": abstained_images,
            "negative_images": negative_images, "negative_alert_images": negative_alerts,
            "negative_alert_rate": negative_alerts / negative_images if negative_images else None,
            "synthetic_smoke": synthetic_smoke, "review_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dataset", type=Path)
    mode.add_argument("--smoke", action="store_true", help="Only the repository's CC0 sample; no accuracy claim")
    parser.add_argument("--split",choices=("val","test"),default="test")
    parser.add_argument("--heldout-only",action="store_true",help="Evaluate a reviewed val/test-only dataset; no training split permitted")
    parser.add_argument("--synthetic-smoke", action="store_true")
    parser.add_argument("--duplicate-review", type=Path)
    parser.add_argument("--threshold", type=float, default=.25)
    parser.add_argument("--operating-threshold", type=float, default=.5)
    parser.add_argument("--strategy", choices=("combined","sequential"), default="combined")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not math.isfinite(args.threshold) or not 0 < args.threshold <= 1:
        parser.error("Threshold must be in (0, 1]")
    if not args.smoke and not args.threshold <= args.operating_threshold <= 1:
        parser.error("Operating threshold must be between minimum score and 1")
    if args.smoke and (args.synthetic_smoke or args.duplicate_review or args.split != "test" or args.heldout_only):
        parser.error("Dataset flags require --dataset")
    if args.output.exists():
        parser.error("Output already exists")
    start = time.perf_counter()
    detector = GroundingDetector(args.model_dir, args.device, args.strategy)
    load_seconds = time.perf_counter()-start
    if args.smoke:
        classes = list(PROMPTS)
        path = Path(__file__).resolve().parents[1]/"examples/workspace-cc0.jpg"
        start = time.perf_counter()
        detections = detector.detect(path, classes, args.threshold)
        result = {**detector.provenance, "smoke_only": True, "review_required": True,
                  "accuracy_measured": False, "prompts": PROMPTS, "threshold": args.threshold,
                  "image_sha256": sha256_file(path), "detections": detections,
                  "elapsed_seconds": time.perf_counter()-start}
    else:
        review = json.loads(args.duplicate_review.read_text(encoding="utf-8")) if args.duplicate_review else None
        result = evaluate(args.dataset, detector, threshold=args.threshold,
                          operating_threshold=args.operating_threshold,
                          duplicate_review=review, synthetic_smoke=args.synthetic_smoke, split=args.split, heldout_only=args.heldout_only)
    result["model_load_seconds"] = load_seconds
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
