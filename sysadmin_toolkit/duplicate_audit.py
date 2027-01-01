"""Bounded, offline cross-split perceptual duplicate screening for COCO datasets."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from .core import InputError
from .dataset import validate_dataset

THRESHOLD = 4
BANDS = (13,13,13,13,12)


def difference_hash(image):
    """64-bit grayscale dHash; a screening heuristic rather than identity proof."""
    from PIL import Image
    pixels = image.convert("L").resize((9,8), Image.Resampling.LANCZOS).tobytes()
    result=0
    for y in range(8):
        for x in range(8):
            result=(result<<1) | (pixels[y*9+x] > pixels[y*9+x+1])
    return result


def bands(value):
    offset=0
    for index,width in enumerate(BANDS):
        yield index, (value >> offset) & ((1<<width)-1)
        offset+=width


def pair_id(first,second):
    return hashlib.sha256(json.dumps(sorted((first,second)),ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()


def scan(root, *, max_comparisons=2_000_000, max_pairs=5000, heldout_only=False):
    """Validate first, then screen across splits. Never delete or change any image.

    At Hamming distance <=4 at least one of five disjoint bands must agree.
    Indexing these bands avoids most all-pairs comparisons. Dense/colliding
    buckets are explicitly bounded and marked incomplete, never considered safe.
    """
    from PIL import Image
    if type(max_comparisons) is not int or type(max_pairs) is not int or min(max_comparisons,max_pairs)<1:
        raise InputError("Positive duplicate scan limits required")
    root=Path(root).resolve()
    validated=validate_dataset(root, heldout_only=heldout_only)
    index=defaultdict(list)
    records=[]; pairs=[]; comparisons=0; complete=True
    for split in validated["counts"]:
        data=json.loads((root/"annotations"/f"instances_{split}2017.json").read_text(encoding="utf-8"))
        current=[]
        for item in sorted(data["images"], key=lambda value: value["file_name"]):
            relative=f"{split}2017/{item['file_name']}"
            with Image.open(root/relative) as image:
                value=difference_hash(image)
            # De-duplicate candidates hit through several equal bands.
            candidates=set()
            for key in bands(value):
                candidates.update(index[key])
                if len(candidates)>max_comparisons-comparisons:
                    complete=False;break
            if not complete: break
            for position in sorted(candidates):
                other_path,other_value=records[position]
                comparisons+=1
                distance=(value^other_value).bit_count()
                if distance<=THRESHOLD:
                    if len(pairs)>=max_pairs:
                        complete=False;break
                    pairs.append({"id":pair_id(other_path,relative),"first":other_path,"second":relative,"distance":distance})
            if not complete: break
            current.append((relative,value))
        if not complete: break
        # Same-split similarities are not cross-split leakage signals.
        for relative,value in current:
            position=len(records);records.append((relative,value))
            for key in bands(value):index[key].append(position)
    # Detect accidental dataset edits between validation and screening.
    if validate_dataset(root, heldout_only=heldout_only)["dataset_sha256"]!=validated["dataset_sha256"]:
        raise InputError("Dataset changed during duplicate scan")
    return {"schema":1,"algorithm":"grayscale-dhash64","threshold":THRESHOLD,
            "dataset_sha256":validated["dataset_sha256"],"complete":complete,
            "comparisons":comparisons,"max_comparisons":max_comparisons,"max_pairs":max_pairs,
            "pairs":pairs,"requires_review":not complete or bool(pairs)}


def verify_review(report, review=None):
    """Fail closed unless every candidate is resolved against this exact dataset."""
    if report.get("complete") is not True:
        raise InputError("Perceptual duplicate scan incomplete; reduce collision-heavy dataset or raise audited limits")
    expected={pair["id"] for pair in report["pairs"]}
    if review is None:
        if expected: raise InputError("Cross-split similarity review required before training")
        return
    if (not isinstance(review,dict) or review.get("schema")!=1
            or review.get("dataset_sha256")!=report["dataset_sha256"]
            or not isinstance(review.get("distinct"),list)):
        raise InputError("Invalid or stale similarity review")
    seen=set()
    for item in review["distinct"]:
        if (not isinstance(item,dict) or not isinstance(item.get("id"),str)
                or item["id"] not in expected or item["id"] in seen
                or not isinstance(item.get("reason"),str) or not item["reason"].strip()
                or len(item["reason"])>1000):
            raise InputError("Each reviewed pair needs a distinct identity and a reason")
        seen.add(item["id"])
    if seen!=expected:
        raise InputError("Similarity review must resolve every current candidate")
