"""Validate licensed COCO-format inventory datasets before training."""
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from .core import InputError
from .model_manifest import CUSTOM_KINDS, sha256_file

SPLITS = ("train", "val", "test")
HELDOUT_SPLITS = ("val", "test")
LICENSES = frozenset({"CC0-1.0", "CC-BY-2.0", "CC-BY-3.0", "CC-BY-4.0", "OWN-AUTHORIZED"})


def validate_dataset(root, *, heldout_only=False):
    root = Path(root).resolve()
    if heldout_only and ((root / "annotations/instances_train2017.json").exists() or (root / "train2017").exists()):
        raise InputError("Held-out-only dataset must not contain a training split")
    splits = HELDOUT_SPLITS if heldout_only else SPLITS
    seen_hashes, seen_groups = {}, {}
    counts, classes, fingerprint = {}, None, hashlib.sha256()
    synthetic = False
    for split in splits:
        path = root / "annotations" / f"instances_{split}2017.json"
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise InputError(f"Missing or invalid {split} annotations") from exc
        fingerprint.update(split.encode()); fingerprint.update(raw)
        if not isinstance(data, dict) or any(not isinstance(data.get(k), list) for k in ("images","annotations","categories")):
            raise InputError(f"Invalid COCO structure in {split}")
        try:
            categories = sorted((c["id"],c["name"]) for c in data["categories"])
        except (KeyError, TypeError) as exc:
            raise InputError("Invalid categories") from exc
        names = [name for _,name in categories]
        if (not names or any(type(i) is not int for i,_ in categories)
                or [i for i,_ in categories] != list(range(1,len(categories)+1))
                or any(not isinstance(n,str) or n not in CUSTOM_KINDS for n in names)
                or len(set(names)) != len(names)):
            raise InputError("Categories must use contiguous IDs starting at 1 and supported unique names")
        if classes is None:
            classes = names
        if names != classes:
            raise InputError("Class order must be identical across splits")
        images = {}
        negatives = set()
        image_dir = (root / f"{split}2017").resolve()
        from PIL import Image
        for image in data["images"]:
            if not isinstance(image,dict):
                raise InputError("Invalid image record")
            key, filename = image.get("id"), image.get("file_name")
            if type(key) is not int or key < 1 or key in images or not isinstance(filename,str):
                raise InputError("Invalid or duplicate image ID")
            file = (image_dir / filename).resolve()
            if not file.is_relative_to(image_dir) or not file.is_file():
                raise InputError("Image path absent or outside its split")
            if image.get("license_id") not in LICENSES:
                raise InputError("Each image must declare an accepted, reviewed license")
            for field in ("creator","source_url","source_group"):
                value = image.get(field)
                if not isinstance(value,str) or not value.strip() or len(value)>500:
                    raise InputError(f"Missing provenance field {field}")
            synthetic |= image["source_url"].startswith("urn:synthetic:")
            group = image["source_group"]
            if group in seen_groups and seen_groups[group] != split:
                raise InputError("Source-group leakage across dataset splits")
            seen_groups[group] = split
            if not 0 < file.stat().st_size <= 20 * 1024 * 1024:
                raise InputError("Image exceeds file size limit or is empty")
            digest = sha256_file(file)
            if digest in seen_hashes:
                raise InputError("Duplicate image bytes across or within dataset splits")
            seen_hashes[digest] = split
            fingerprint.update(bytes.fromhex(digest))
            try:
                with Image.open(file) as im:
                    width,height = im.size
                    if im.width*im.height > 40_000_000:
                        raise InputError("Image exceeds pixel limit")
                    if im.getexif().get(274,1) != 1:
                        raise InputError("Normalize EXIF orientation before annotation")
                    im.load()
            except (OSError,ValueError) as exc:
                raise InputError("Invalid dataset image") from exc
            if (width,height) != (image.get("width"),image.get("height")):
                raise InputError("Image dimensions do not match annotations")
            images[key] = (width,height)
            if "negative_reviewed" in image:
                if image["negative_reviewed"] is not True:
                    raise InputError("Negative review marker must be true")
                negatives.add(key)
        if not images:
            raise InputError(f"Empty {split} image set")
        ids=set(); class_counts=Counter(); annotated=set()
        for ann in data["annotations"]:
            if not isinstance(ann,dict):
                raise InputError("Invalid annotation")
            id_,image_id,cat,bbox=ann.get("id"),ann.get("image_id"),ann.get("category_id"),ann.get("bbox")
            if type(id_) is not int or id_ in ids or type(image_id) is not int or image_id not in images or type(cat) is not int or cat not in range(1,len(classes)+1):
                raise InputError("Invalid annotation identity")
            ids.add(id_)
            annotated.add(image_id)
            if not isinstance(bbox,list) or len(bbox)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in bbox):
                raise InputError("Invalid bounding box")
            x,y,w,h=bbox; width,height=images[image_id]
            area=ann.get("area")
            if min(x,y)<0 or min(w,h)<=0 or x+w>width+1e-6 or y+h>height+1e-6 or type(area) not in (int,float) or not math.isclose(area,w*h,rel_tol=1e-5) or ann.get("iscrowd") != 0:
                raise InputError("Bounding box outside image, incorrect area or crowd annotation")
            class_counts[classes[cat-1]]+=1
        if negatives & annotated:
            raise InputError("Reviewed negative image contains annotations")
        if set(images) - annotated != negatives:
            raise InputError("Images without target annotations require explicit negative review")
        if set(class_counts)!=set(classes):
            raise InputError(f"Every class must have labeled examples in {split}")
        counts[split]={"images":len(images),"objects":dict(class_counts),"negative_images":len(negatives)}
    return {"classes":classes,"counts":counts,"dataset_sha256":fingerprint.hexdigest(), "synthetic": synthetic}
