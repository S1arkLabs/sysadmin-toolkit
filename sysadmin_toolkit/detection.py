"""Local IT equipment detection using the official YOLOX-Tiny COCO ONNX model.

No weights are bundled. The expected raw output is pinned by model SHA-256.
"""
import hashlib
import math
from collections import Counter
from pathlib import Path

from .core import InputError
from .model_manifest import verify_custom_model

MODEL_SHA256 = "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"
MODEL_SIZE = 20219662
INPUT_SIZE = 416
# Standard zero-based COCO class indexes, not a custom IT dataset.
IT_CLASSES = {62: "display_candidate", 63: "laptop", 64: "mouse",
              66: "keyboard", 67: "cell_phone"}


def numpy_module():
    try:
        import numpy as np
    except ImportError as exc:
        raise InputError("Vision detector requires the optional detection extra: pip install '.[detection]'") from exc
    return np


def verify_model(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != ".onnx" or path.stat().st_size != MODEL_SIZE:
        raise InputError("Expected the pinned official YOLOX-Tiny ONNX model (see docs/detection.md)")
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != MODEL_SHA256:
        raise InputError("Model SHA-256 does not match the supported official YOLOX-Tiny model")
    return path


def prepare_image(path):
    """Letterbox a local photo to top-left aligned BGR float32 NCHW."""
    np = numpy_module()
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:
        raise InputError("Pillow is required: pip install '.[detection]'") from exc
    path = Path(path).resolve(strict=True)
    if not path.is_file() or not 0 < path.stat().st_size <= 20 * 1024 * 1024:
        raise InputError("Image must be a nonempty file no larger than 20 MiB")
    try:
        with Image.open(path) as image:
            if image.width * image.height > 40_000_000:
                raise InputError("Image exceeds 40 million pixels")
            image = ImageOps.exif_transpose(image).convert("RGB")
            width, height = image.size
            scale = min(INPUT_SIZE / width, INPUT_SIZE / height)
            resized_width = max(1, int(width * scale))
            resized_height = max(1, int(height * scale))
            resized = image.resize((resized_width, resized_height), Image.Resampling.BILINEAR)
            canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, dtype=np.uint8)
            canvas[:resized_height, :resized_width] = np.asarray(resized)[:, :, ::-1]
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise InputError("Unsupported or oversized image") from exc
    return np.ascontiguousarray(canvas.transpose(2, 0, 1)[None], dtype=np.float32), (width, height), scale


def intersection_over_union(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    overlap = max(0, right - left) * max(0, bottom - top)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - overlap
    return overlap / union if union > 0 else 0


def suppress(detections, iou_threshold):
    """Class-agnostic NMS avoids duplicate counts for overlapping competing labels."""
    kept = []
    for detection in sorted(detections, key=lambda x: -x["score"]):
        if not any(intersection_over_union(detection["box"], previous["box"]) > iou_threshold
                   for previous in kept):
            kept.append(detection)
    return kept


def decode_output(output, size, scale, *, min_confidence=0.5, iou_threshold=0.45, class_names=None):
    """Decode raw YOLOX offsets at strides 8, 16, 32; filter IT classes."""
    np = numpy_module()
    if not (math.isfinite(min_confidence) and 0 < min_confidence <= 1):
        raise InputError("Detection confidence must be in (0, 1]")
    if not (math.isfinite(iou_threshold) and 0 < iou_threshold <= 1):
        raise InputError("IoU threshold must be in (0, 1]")
    output = np.asarray(output)
    mapping = IT_CLASSES if class_names is None else dict(enumerate(class_names))
    class_count = 80 if class_names is None else len(class_names)
    if output.shape != (1, 3549, 5 + class_count):
        raise InputError("Unexpected YOLOX-Tiny output shape")
    width, height = size
    if width <= 0 or height <= 0 or not math.isfinite(scale) or scale <= 0:
        raise InputError("Invalid image dimensions or scale")
    rows = output[0]
    grid = []
    for stride in (8, 16, 32):
        side = INPUT_SIZE // stride
        grid.extend((x, y, stride) for y in range(side) for x in range(side))
    results = []
    for row, (gx, gy, stride) in zip(rows, grid):
        if not np.isfinite(row).all() or not 0 <= row[4] <= 1:
            continue
        class_id = int(np.argmax(row[5:]))
        probability = float(row[5 + class_id])
        if class_id not in mapping or not 0 <= probability <= 1:
            continue
        score = float(row[4]) * probability
        if score < min_confidence or abs(float(row[2])) > 20 or abs(float(row[3])) > 20:
            continue
        cx = (float(row[0]) + gx) * stride / scale
        cy = (float(row[1]) + gy) * stride / scale
        w = math.exp(float(row[2])) * stride / scale
        h = math.exp(float(row[3])) * stride / scale
        box = [max(0.0, min(width, cx - w / 2)), max(0.0, min(height, cy - h / 2)),
               max(0.0, min(width, cx + w / 2)), max(0.0, min(height, cy + h / 2))]
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        results.append({"kind": mapping[class_id], ("coco_class_id" if class_names is None else "class_id"): class_id,
                        "score": score, "box": box})
    results = suppress(results, iou_threshold)
    return [{**r, "score": round(r["score"], 4), "box": [round(x, 2) for x in r["box"]]}
            for r in results]


class EquipmentDetector:
    """Load a verified model once, run CPU inference for each selected photo."""

    def __init__(self, model, manifest=None, *, allow_synthetic_smoke=False):
        self.class_names = None
        self.model_name = "YOLOX-Tiny COCO"
        if manifest is None:
            model = verify_model(model)
        else:
            model, data = verify_custom_model(model, manifest, allow_synthetic_smoke=allow_synthetic_smoke)
            self.class_names = data["classes"]
            self.model_name = data["model_id"]
        class_count = 80 if self.class_names is None else len(self.class_names)
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise InputError("ONNX Runtime is required: pip install '.[detection]'") from exc
        # Inventory inference must not opt in to provider telemetry.
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        inputs, outputs = self.session.get_inputs(), self.session.get_outputs()
        if (len(inputs) != 1 or inputs[0].shape != [1, 3, 416, 416]
                or inputs[0].type != "tensor(float)" or len(outputs) != 1
                or outputs[0].shape != [1, 3549, 5 + class_count] or outputs[0].type != "tensor(float)"):
            raise InputError("Unexpected model input/output contract")
        self.input_name = inputs[0].name

    def detect(self, path, *, min_confidence=0.5):
        data, dimensions, scale = prepare_image(path)
        output = self.session.run(None, {self.input_name: data})[0]
        detections = decode_output(output, dimensions, scale, min_confidence=min_confidence, class_names=self.class_names)
        counts = dict(sorted(Counter(d["kind"] for d in detections).items()))
        return {"image": str(path), "model": self.model_name,
                "image_size": {"width": dimensions[0], "height": dimensions[1]},
                "status": "review_candidates" if detections else "no_supported_objects",
                "minimum_confidence": min_confidence, "detections": detections,
                "counts": counts, "review_required": True}
