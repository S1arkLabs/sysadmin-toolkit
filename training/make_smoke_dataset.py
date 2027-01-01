"""Generate fictional geometry for a pipeline smoke test, never a real corpus."""
import argparse
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sysadmin_toolkit.dataset import validate_dataset
from sysadmin_toolkit.duplicate_audit import scan

CLASSES = ["monitor", "chair"]
SPLIT_COUNTS = {"train": 24, "val": 8, "test": 8}
SOURCE = "urn:synthetic:s1ark-inventory-smoke-v1"


def generate(output, seed=41):
    from PIL import Image, ImageDraw

    root = Path(output)
    root.mkdir(parents=True, exist_ok=False)
    (root / "annotations").mkdir()
    rng = random.Random(seed)
    for split, count in SPLIT_COUNTS.items():
        dest = root / f"{split}2017"
        dest.mkdir()
        data = {"info": {"description": "SYNTHETIC PIPELINE TEST ONLY"},
                "images": [], "annotations": [],
                "categories": [{"id": i + 1, "name": name} for i, name in enumerate(CLASSES)]}
        for index in range(count):
            image = Image.new("RGB", (416, 416))
            d = ImageDraw.Draw(image)
            # Deliberately varied background to exercise image decoding and duplicate screening.
            for y in range(0, 416, 26):
                for x in range(0, 416, 26):
                    shade = rng.randint(55, 205)
                    d.rectangle((x, y, x + 25, y + 25), fill=(shade, shade, shade))
            x, y = rng.randint(30, 190), rng.randint(30, 190)
            w, h = rng.randint(100, 185), rng.randint(100, 185)
            dark = (20, 33, 48)
            color = (rng.randint(25, 100), rng.randint(110, 210), rng.randint(140, 240))
            cat = index % len(CLASSES) + 1
            if cat == 1:  # Monitor illustration.
                d.rectangle((x, y, x+w-1, y+int(.75*h)-1), fill=dark)
                d.rectangle((x+8, y+8, x+w-9, y+int(.75*h)-9), fill=color)
                d.rectangle((x+w//2-5, y+int(.75*h), x+w//2+5, y+h-12), fill=dark)
                d.rectangle((x+w//4, y+h-12, x+3*w//4, y+h-1), fill=dark)
            else:  # Chair illustration.
                d.rectangle((x+w//5, y, x+4*w//5-1, y+h//2), fill=dark)
                d.rectangle((x, y+h//2, x+w-1, y+h//2+14), fill=color)
                d.rectangle((x+8, y+h//2+15, x+19, y+h-1), fill=dark)
                d.rectangle((x+w-20, y+h//2+15, x+w-9, y+h-1), fill=dark)
            name = f"synthetic-{split}-{index:03d}.png"
            image.save(dest / name)
            id_ = index + 1
            data["images"].append({"id": id_, "file_name": name, "width": 416, "height": 416,
                                   "license_id": "CC0-1.0", "creator": "S1arkLabs synthetic fixture",
                                   "source_url": SOURCE, "source_group": f"synthetic-{seed}-{split}-{index}"})
            data["annotations"].append({"id": id_, "image_id": id_, "category_id": cat,
                                        "bbox": [x, y, w, h], "area": w*h, "iscrowd": 0})
        (root / "annotations" / f"instances_{split}2017.json").write_text(
            json.dumps(data, indent=2), encoding="utf-8")
    audit = validate_dataset(root)
    report = scan(root)
    if report["requires_review"] or report["dataset_sha256"] != audit["dataset_sha256"]:
        raise RuntimeError("Synthetic fixture failed independent duplicate screening; no training permitted")
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=41)
    args = parser.parse_args()
    print(json.dumps(generate(args.output, args.seed), indent=2))
