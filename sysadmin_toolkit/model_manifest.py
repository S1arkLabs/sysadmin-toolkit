"""Contract for separately trained, explicitly trusted inventory YOLOX models."""
import hashlib
import json
import re
from pathlib import Path
from .core import InputError

CUSTOM_KINDS = ("computer", "laptop", "monitor", "printer", "thin-client", "server",
                "network", "cell_phone", "keyboard", "mouse", "desk", "chair")


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_manifest(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError("Cannot load custom model manifest") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("architecture") != "yolox-raw-416":
        raise InputError("Unsupported model manifest contract")
    names = data.get("classes")
    if (not isinstance(names, list) or not names or len(names) > len(CUSTOM_KINDS)
            or any(not isinstance(x, str) or x not in CUSTOM_KINDS for x in names)
            or len(set(names)) != len(names)):
        raise InputError("Manifest classes must be unique supported equipment categories")
    if not isinstance(data.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["sha256"]):
        raise InputError("Expected model SHA-256")
    if type(data.get("size_bytes")) is not int or not 1 <= data["size_bytes"] <= 256 * 1024 * 1024:
        raise InputError("Invalid model size")
    if not isinstance(data.get("model_id"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", data["model_id"]):
        raise InputError("Invalid model ID")
    return data


def verify_custom_model(model, manifest, *, allow_synthetic_smoke=False):
    path = Path(model).resolve(strict=True)
    data = read_manifest(manifest)
    if data.get("synthetic_smoke", False) is not False and not (allow_synthetic_smoke and data.get("synthetic_smoke") is True):
        raise InputError("Synthetic smoke-test model is not approved for deployment")
    if not path.is_file() or path.suffix.lower() != ".onnx" or path.stat().st_size != data["size_bytes"]:
        raise InputError("Custom model file does not match manifest")
    if sha256_file(path) != data["sha256"]:
        raise InputError("Custom model SHA-256 mismatch")
    return path, data


def create_manifest(model, model_id, classes, *, dataset_sha256):
    path = Path(model)
    if not re.fullmatch(r"[a-f0-9]{64}", dataset_sha256):
        raise InputError("Expected dataset fingerprint")
    return {"schema_version": 1, "architecture": "yolox-raw-416", "model_id": model_id,
            "classes": list(classes), "size_bytes": path.stat().st_size, "sha256": sha256_file(path),
            "dataset_sha256": dataset_sha256, "review_required": True}
