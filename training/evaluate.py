"""Evaluate the exported runtime's predictions using held-out COCO AP metrics."""
import json
import platform
import time
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.detection import EquipmentDetector
from sysadmin_toolkit.dataset import validate_dataset
from sysadmin_toolkit.model_manifest import read_manifest, sha256_file
from training.benchmark_pretrained import operating_counts, timings


def evaluate(dataset, model, manifest, *, score=.001, operating_threshold=.5, split="test"):
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval
    if not 0 < score <= operating_threshold <= 1:
        raise ValueError("Operating threshold must be between minimum score and 1")
    if split not in ("val", "test"):
        raise ValueError("Only validation or test split can be evaluated")
    root = Path(dataset)
    audit = validate_dataset(root)
    metadata = read_manifest(manifest)
    if audit["dataset_sha256"] != metadata.get("dataset_sha256") or audit["classes"] != metadata["classes"]:
        raise ValueError("Held-out dataset does not match model manifest")
    start = time.perf_counter()
    detector = EquipmentDetector(model, manifest, allow_synthetic_smoke=audit["synthetic"])
    load_seconds = time.perf_counter()-start
    coco = COCO(str(root / f"annotations/instances_{split}2017.json"))
    predictions, seconds = [], []
    counts = {k: {"tp": 0, "fp": 0, "fn": 0} for k in audit["classes"]}
    no_detection_images = 0
    negative_images = negative_alerts = 0
    for image_id in coco.getImgIds():
        image=coco.loadImgs([image_id])[0]
        start = time.perf_counter()
        result=detector.detect(root/f"{split}2017"/image["file_name"], min_confidence=score)
        seconds.append(time.perf_counter()-start)
        truth = []
        for ann in coco.loadAnns(coco.getAnnIds(imgIds=[image_id])):
            x,y,w,h = ann["bbox"]
            truth.append({"kind": audit["classes"][ann["category_id"]-1], "box": [x,y,x+w,y+h]})
        for kind, values in operating_counts(truth, result["detections"], audit["classes"], operating_threshold).items():
            for key, value in values.items():
                counts[kind][key] += value
        has_detection = any(d["score"] >= operating_threshold for d in result["detections"])
        no_detection_images += not has_detection
        if not truth:
            negative_images += 1
            negative_alerts += has_detection
        for obj in result["detections"]:
            x,y,r,b=obj["box"]
            predictions.append({"image_id":image_id,"category_id":obj["class_id"]+1,
                                "bbox":[x,y,r-x,b-y],"score":obj["score"]})
    if validate_dataset(root)["dataset_sha256"] != audit["dataset_sha256"]:
        raise ValueError("Dataset changed during evaluation")
    if predictions:
        detections=coco.loadRes(predictions)
    else:
        detections=COCO()
        detections.dataset={"images":coco.dataset["images"],"categories":coco.dataset["categories"],"annotations":[]}
        detections.createIndex()
    evaluator=COCOeval(coco,detections,"bbox")
    evaluator.evaluate();evaluator.accumulate();evaluator.summarize()
    per_class={}
    for i,name in enumerate(audit["classes"]):
        scores=evaluator.eval["precision"][:,:,i,0,-1]
        valid=scores[scores>=0]
        per_class[name]=float(valid.mean()) if valid.size else None
    import onnxruntime
    return {**timings(seconds), "model_load_seconds": load_seconds,
            "device": "cpu", "hardware": platform.processor() or platform.machine(),
            "onnxruntime": onnxruntime.__version__, "providers": detector.session.get_providers(),
            "classes": audit["classes"], "operating_threshold": operating_threshold,
            "operating_counts_iou50": counts, "no_detection_images": no_detection_images,
            "negative_images": negative_images, "negative_alert_images": negative_alerts,
            "negative_alert_rate": negative_alerts / negative_images if negative_images else None,
            "model_sha256":sha256_file(model),"dataset_sha256":audit["dataset_sha256"],
            "split": split, "evaluated_images": len(coco.getImgIds()),
            "test_images":len(coco.getImgIds()) if split == "test" else None,"predictions":len(predictions),
            "minimum_score":score,"mAP_50_95":float(evaluator.stats[0]),
            "mAP_50":float(evaluator.stats[1]),"mAP_75":float(evaluator.stats[2]),
            "class_mAP_50_95":per_class,"review_required":True, "synthetic_smoke":audit["synthetic"]}


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",required=True,type=Path)
    parser.add_argument("--model",required=True,type=Path)
    parser.add_argument("--manifest",required=True,type=Path)
    parser.add_argument("--split",choices=("val","test"),default="test")
    parser.add_argument("--score",type=float,default=.001)
    parser.add_argument("--operating-threshold",type=float,default=.5)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    with args.output.open("x",encoding="utf-8") as output:
        json.dump(evaluate(args.dataset,args.model,args.manifest,score=args.score,
                           operating_threshold=args.operating_threshold,split=args.split),output,indent=2,allow_nan=False)
