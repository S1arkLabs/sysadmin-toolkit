"""Offline Grounding DINO inference shared by the benchmark and web pilot."""
import math
import os
from collections import Counter
from pathlib import Path
from threading import Lock

from .core import InputError
from .detection import intersection_over_union
from .model_manifest import sha256_file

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
        try:
            import torch
            import transformers
            from transformers import AutoProcessor, AutoModelForZeroShotObjectDetection
        except ImportError as exc:
            raise InputError("Install the grounding extra and compatible PyTorch/torchvision") from exc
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

    @staticmethod
    def load_image(path):
        from PIL import Image, ImageOps
        path = Path(path)
        if not 0 < path.stat().st_size <= 20*1024*1024:
            raise InputError("Invalid image file size")
        with Image.open(path) as source:
            if source.width * source.height > 40_000_000:
                raise InputError("Image too large")
            image = ImageOps.exif_transpose(source).convert("RGB")
        return image

    def detect(self, path, classes, threshold):
        return self.detect_image(self.load_image(path), classes, threshold)

    def detect_image(self, image, classes, threshold):
        if not math.isfinite(threshold) or not 0 < threshold <= 1:
            raise InputError("Invalid detection threshold")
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


class GroundingWebDetector:
    """Adapt the shared inference implementation to the existing review API."""
    model_name = "Grounding DINO Tiny (pilot)"

    def __init__(self, directory, device="cpu"):
        self.backend = GroundingDetector(directory, device)
        # A dashboard request and the background capture worker share one model.
        self._lock = Lock()

    def detect(self, path, *, min_confidence=0.5):
        if not math.isfinite(min_confidence) or not 0 < min_confidence <= 1:
            raise InputError("Invalid detection threshold")
        image = self.backend.load_image(path)
        with self._lock:
            detections = self.backend.detect_image(image, tuple(PROMPTS), min_confidence)
        width, height = image.size
        return {"image": str(path), "model": self.model_name,
                "image_size": {"width": width, "height": height},
                "status": "review_candidates" if detections else "no_supported_objects",
                "minimum_confidence": min_confidence, "detections": detections,
                "counts": dict(sorted(Counter(d["kind"] for d in detections).items())),
                "review_required": True}
