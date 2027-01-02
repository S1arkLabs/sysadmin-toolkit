"""Offline Open Images subset conversion with explicit per-image review gates."""
import csv
import json
import math
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .core import InputError
from .dataset import LICENSES, SPLITS, HELDOUT_SPLITS, validate_dataset
from .model_manifest import CUSTOM_KINDS, sha256_file

UPSTREAM = {"train": "train", "val": "validation", "test": "test"}
REVIEW_FIELDS = {"image_id", "split", "source_group", "sha256", "license_id", "approved"}
BOX_FIELDS = {"ImageID", "LabelName", "Confidence", "XMin", "XMax", "YMin", "YMax",
              "IsGroupOf", "IsDepiction", "IsInside"}
META_FIELDS = {"ImageID", "Author", "OriginalLandingURL", "License", "Title"}
CC_URLS = {f"https://creativecommons.org/licenses/by/{v}/": f"CC-BY-{v}" for v in ("2.0", "3.0", "4.0")}
CC_URLS["https://creativecommons.org/publicdomain/zero/1.0/"] = "CC0-1.0"


def rows(path, fields):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not fields <= set(reader.fieldnames or ()) or len(set(reader.fieldnames or ())) != len(reader.fieldnames or ()):
            raise InputError(f"Missing or duplicate CSV columns: {Path(path).name}")
        for row in reader:
            if None in row or any(row.get(k) is None for k in fields):
                raise InputError(f"Malformed CSV row: {Path(path).name}")
            yield row


def negative_candidate(row):
    """Old review CSVs are positive-only; negatives must be explicitly declared."""
    value = row.get("negative", "no")
    if value not in ("yes", "no"):
        raise InputError("Negative review flag must be yes or no")
    return value == "yes"


def review_evidence_url(row):
    """Preserve optional independent rights evidence; reject unsafe URL formats."""
    value = row.get("license_evidence_url", "")
    if not value:
        return ""
    if not value.startswith(("https://", "http://")) or "\\" in value or len(value) > 500 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise InputError("Invalid license evidence URL")
    try:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            raise ValueError("unsafe URL")
    except ValueError as exc:
        raise InputError("Invalid license evidence URL") from exc
    return value


def read_review(path, *, heldout_only=False):
    splits = HELDOUT_SPLITS if heldout_only else SPLITS
    reviewed = {split: {} for split in splits}
    seen, groups = set(), {}
    for row in rows(path, REVIEW_FIELDS):
        image_id, split, group = (row[k].strip() for k in ("image_id", "split", "source_group"))
        if (not re.fullmatch(r"[0-9a-f]{16}", image_id) or split not in splits or image_id in seen
                or not group or len(group) > 500 or not re.fullmatch(r"[a-f0-9]{64}", row["sha256"])
                or row["license_id"] not in LICENSES - {"OWN-AUTHORIZED"} or row["approved"] != "yes"):
            raise InputError("Invalid, duplicate or unapproved image review")
        if group in groups and groups[group] != split:
            raise InputError("Reviewed source group crosses splits")
        if negative_candidate(row):
            names = row.get("negative_classes", "").split(";")
            if not names or names != sorted(set(names)) or any(name not in CUSTOM_KINDS for name in names):
                raise InputError("Negative approval requires the exact reviewed class list")
        groups[group] = split
        seen.add(image_id)
        reviewed[split][image_id] = {**row, "source_group": group,
                                     "negative": "yes" if negative_candidate(row) else "no",
                                     "license_evidence_url": review_evidence_url(row)}
    if any(not reviewed[s] for s in splits):
        raise InputError("Every split requires approved images")
    return reviewed


def read_mapping(path):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InputError("Duplicate class mapping")
            result[key] = value
        return result
    mapping = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    if (not isinstance(mapping, dict) or not mapping or any(not re.fullmatch(r"/(?:m|g)/[A-Za-z0-9_]+", k)
            or not isinstance(v, str) or v not in CUSTOM_KINDS for k, v in mapping.items())
            or len(set(mapping.values())) != len(mapping)):
        raise InputError("Map distinct Open Images MIDs to distinct supported equipment classes")
    return mapping


def read_metadata(path, reviewed):
    metadata = {}
    for row in rows(path, META_FIELDS):
        identity = row["ImageID"]
        if identity not in reviewed:
            continue
        license_url = row["License"].strip().replace("http://creativecommons.org/", "https://creativecommons.org/", 1).rstrip("/") + "/"
        url = urlsplit(row["OriginalLandingURL"].strip())
        if (identity in metadata or CC_URLS.get(license_url) != reviewed[identity]["license_id"]
                or not row["Author"].strip() or len(row["Author"].strip()) > 500
                or url.scheme not in ("http", "https") or not url.netloc or url.username or url.password
                or len(url.geturl()) > 500):
            raise InputError("Missing, inconsistent or unlicensed image metadata")
        metadata[identity] = {"creator": row["Author"].strip(), "source_url": url.geturl(),
                              "license_id": CC_URLS[license_url], "license_url": license_url,
                              "title": row["Title"][:500]}
    if set(metadata) != set(reviewed):
        raise InputError("Approved image missing upstream metadata")
    return metadata


def read_boxes(path, reviewed, mapping):
    boxes = {key: [] for key in reviewed}
    for row in rows(path, BOX_FIELDS):
        identity, mid = row["ImageID"], row["LabelName"]
        if identity not in reviewed or mid not in mapping:
            continue
        # Dropping an invalid target box would create an unlabeled training object.
        if row["Confidence"] != "1" or any(row[k] != "0" for k in ("IsGroupOf", "IsDepiction", "IsInside")):
            raise InputError("Approved image has unsupported target annotation; remove or re-review image")
        try:
            xmin, xmax, ymin, ymax = (float(row[k]) for k in ("XMin", "XMax", "YMin", "YMax"))
        except ValueError as exc:
            raise InputError("Invalid normalized bounding box") from exc
        if not all(math.isfinite(v) for v in (xmin, xmax, ymin, ymax)) or not (0 <= xmin < xmax <= 1 and 0 <= ymin < ymax <= 1):
            raise InputError("Invalid normalized bounding box")
        box = (mapping[mid], xmin, xmax, ymin, ymax)
        boxes[identity].append(box)
    for identity, values in boxes.items():
        negative = negative_candidate(reviewed[identity])
        if negative and values:
            raise InputError("Negative image conflicts with existing target annotations")
        if (not negative and not values) or len(set(values)) != len(values):
            raise InputError("Approved image has missing or duplicate target annotations")
    return boxes


def convert(source, review, mapping_file, output, *, heldout_only=False):
    """Export only locally supplied, reviewed images; no downloads or source modifications."""
    from PIL import Image
    source, output = Path(source).resolve(), Path(output).absolute()
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise InputError("Output must be a new directory under an existing parent")
    reviewed, mapping = read_review(review, heldout_only=heldout_only), read_mapping(mapping_file)
    classes = sorted(mapping.values())
    for split_rows in reviewed.values():
        for row in split_rows.values():
            if negative_candidate(row) and row["negative_classes"] != ";".join(classes):
                raise InputError("Negative approval class list differs from the active mapping")
    categories = [{"id": i+1, "name": name} for i, name in enumerate(classes)]
    attribution = []
    with tempfile.TemporaryDirectory(prefix=".inventory-import-", dir=output.parent) as tmp:
        stage = Path(tmp)/"dataset"
        (stage/"annotations").mkdir(parents=True)
        for split in reviewed:
            upstream = source/UPSTREAM[split]
            metadata = read_metadata(upstream/"metadata.csv", reviewed[split])
            boxes = read_boxes(upstream/"boxes.csv", reviewed[split], mapping)
            image_dir = (upstream/"images").resolve()
            destination = stage/f"{split}2017"; destination.mkdir()
            data = {"images": [], "annotations": [], "categories": categories}
            for i, identity in enumerate(sorted(reviewed[split]), 1):
                filename = identity+".jpg"
                path = image_dir/filename
                if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 20*1024*1024:
                    raise InputError("Missing or invalid reviewed image file")
                shutil.copyfile(path, destination/filename)
                copied = destination/filename
                if sha256_file(copied) != reviewed[split][identity]["sha256"]:
                    raise InputError("Reviewed image SHA-256 mismatch")
                with Image.open(copied) as image:
                    width, height = image.size
                    if image.format != "JPEG" or width*height > 40_000_000 or image.getexif().get(274,1) != 1:
                        raise InputError("Use orientation-normalized JPEG images matching upstream coordinates")
                    image.load()
                info = {**metadata[identity], "source_group": reviewed[split][identity]["source_group"],
                        "openimages_id": identity}
                if negative_candidate(reviewed[split][identity]):
                    info["negative_reviewed"] = True
                if reviewed[split][identity]["license_evidence_url"]:
                    info["license_evidence_url"] = reviewed[split][identity]["license_evidence_url"]
                data["images"].append({"id": i, "file_name": filename, "width": width, "height": height, **info})
                attribution.append({"split": split, "file_name": filename, **info})
                for name, xmin, xmax, ymin, ymax in sorted(boxes[identity]):
                    x,y = xmin*width, ymin*height
                    w,h = xmax*width-x, ymax*height-y
                    data["annotations"].append({"id":len(data["annotations"])+1, "image_id":i,
                        "category_id":classes.index(name)+1, "bbox":[x,y,w,h], "area":w*h, "iscrowd":0})
            (stage/"annotations"/f"instances_{split}2017.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),encoding="utf-8")
        audit = validate_dataset(stage, heldout_only=heldout_only)
        (stage/"attribution.json").write_text(json.dumps({"annotation_source":"Open Images V7", "annotation_license":"CC-BY-4.0",
            "annotation_url":"https://storage.googleapis.com/openimages/web/download_v7.html", "changes":"Selected classes/images; converted normalized boxes to COCO pixel coordinates; images copied unchanged.",
            "images":attribution},ensure_ascii=False,indent=2),encoding="utf-8")
        (stage/"audit.json").write_text(json.dumps(audit,indent=2),encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise InputError("Output appeared during import")
        stage.rename(output)
    return audit


def shortlist(source, mapping_file, output, *, per_class=100, seed="s1arklabs-v1", splits=SPLITS):
    """List candidate IDs from official CSVs; never mark an item as reviewed."""
    import hashlib
    if type(per_class) is not int or not 1 <= per_class <= 10000:
        raise InputError("Per-class shortlist limit must be 1–10000")
    if not splits or len(set(splits)) != len(splits) or any(s not in SPLITS for s in splits):
        raise InputError("Choose distinct supported splits")
    splits = tuple(s for s in SPLITS if s in splits)
    mapping = read_mapping(mapping_file)
    selected = []
    for split in splits:
        upstream = Path(source)/UPSTREAM[split]
        candidates, reject = {}, set()
        for row in rows(upstream/"boxes.csv", BOX_FIELDS):
            identity, mid = row["ImageID"], row["LabelName"]
            if mid not in mapping or not re.fullmatch(r"[0-9a-f]{16}", identity):
                continue
            if row["Confidence"] != "1" or any(row[k] != "0" for k in ("IsGroupOf", "IsDepiction", "IsInside")):
                reject.add(identity)
            else:
                candidates.setdefault(identity,set()).add(mapping[mid])
        eligibility = {}
        for row in rows(upstream/"metadata.csv", META_FIELDS):
            identity = row["ImageID"]
            if identity not in candidates or identity in reject:
                continue
            license_url = row["License"].strip().replace("http://creativecommons.org/", "https://creativecommons.org/", 1).rstrip("/") + "/"
            if license_url in CC_URLS and row["Author"].strip() and row["OriginalLandingURL"].startswith(("https://", "http://")):
                eligibility[identity]=(CC_URLS[license_url],row["Author"],row["OriginalLandingURL"])
        priority = lambda key: hashlib.sha256((seed+":"+split+":"+key).encode()).hexdigest()
        chosen=set()
        for name in sorted(mapping.values()):
            ranked=sorted((key for key in eligibility if name in candidates[key]),key=priority)
            chosen.update(ranked[:per_class])
        for identity in sorted(chosen):
            license_id, author, url = eligibility[identity]
            # Keep untrusted author text inert if the review CSV is opened in a spreadsheet.
            safe_author = "'"+author if author.lstrip().startswith(("=","+","-","@")) or author.startswith(("\t","\r","\n")) else author
            selected.append(dict(image_id=identity,split=split,source_group="",sha256="",license_id=license_id,approved="no",
                                 classes=";".join(sorted(candidates[identity])),creator=safe_author,source_url=url))
    with Path(output).open("x",encoding="utf-8",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=["image_id","split","source_group","sha256","license_id","approved","classes","creator","source_url"])
        writer.writeheader();writer.writerows(selected)
    return {"candidates":len(selected),"approved":0,"by_split":{s:sum(r["split"]==s for r in selected) for s in splits}}
