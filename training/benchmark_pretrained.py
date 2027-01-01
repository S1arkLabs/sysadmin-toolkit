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
    def __init__(self, directory, device):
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
                           "device": device,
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


def timings(samples):
    ordered = sorted(samples)
    return {"median_seconds": statistics.median(ordered),
            "p95_seconds": ordered[math.ceil(.95*len(ordered))-1]}


def evaluate(dataset, detector, *, threshold=.25, duplicate_review=None, synthetic_smoke=False):
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval
    root = Path(dataset)
    audit = validate_dataset(root)
    if audit["synthetic"] != synthetic_smoke:
        raise InputError("Synthetic datasets must be explicitly opted in")
    report = scan(root)
    if report["dataset_sha256"] != audit["dataset_sha256"]:
        raise InputError("Dataset changed during review")
    verify_review(report, duplicate_review)
    classes = audit["classes"]
    coco = COCO(str(root/"annotations/instances_test2017.json"))
    predictions, seconds = [], []
    for image_id in coco.getImgIds():
        item = coco.loadImgs([image_id])[0]
        start = time.perf_counter()
        detections = detector.detect(root/"test2017"/item["file_name"], classes, threshold)
        seconds.append(time.perf_counter()-start)
        for det in detections:
            x,y,r,b = det["box"]
            predictions.append({"image_id": image_id, "category_id": classes.index(det["kind"])+1,
                                "bbox": [x,y,r-x,b-y], "score": det["score"]})
    if validate_dataset(root)["dataset_sha256"] != audit["dataset_sha256"]:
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
            "test_images": len(seconds), "predictions": len(predictions), "minimum_score": threshold,
            "mAP_50_95": float(evaluator.stats[0]), "mAP_50": float(evaluator.stats[1]),
            "mAP_75": float(evaluator.stats[2]), "class_mAP_50_95": per_class,
            "synthetic_smoke": synthetic_smoke, "review_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dataset", type=Path)
    mode.add_argument("--smoke", action="store_true", help="Only the repository's CC0 sample; no accuracy claim")
    parser.add_argument("--synthetic-smoke", action="store_true")
    parser.add_argument("--duplicate-review", type=Path)
    parser.add_argument("--threshold", type=float, default=.25)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not math.isfinite(args.threshold) or not 0 < args.threshold <= 1:
        parser.error("Threshold must be in (0, 1]")
    if args.smoke and (args.synthetic_smoke or args.duplicate_review):
        parser.error("Dataset flags require --dataset")
    if args.output.exists():
        parser.error("Output already exists")
    start = time.perf_counter()
    detector = GroundingDetector(args.model_dir, args.device)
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
                          duplicate_review=review, synthetic_smoke=args.synthetic_smoke)
    result["model_load_seconds"] = load_seconds
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
