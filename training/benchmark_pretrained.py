"""Experimental, local-only benchmark of a pinned pretrained inventory detector."""
import argparse
import json
import math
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

# Keep the existing benchmark import surface while sharing packaged inference.
from sysadmin_toolkit.grounding import (
    MODEL_ID, REVISION, WEIGHTS_SHA256, FILES, PROMPTS, GroundingDetector,
    prompt_spans, token_spans, choose_labels, decode,
)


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
