"""Evaluate the exported runtime's predictions using held-out COCO AP metrics."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.detection import EquipmentDetector
from sysadmin_toolkit.dataset import validate_dataset
from sysadmin_toolkit.model_manifest import read_manifest, sha256_file


def evaluate(dataset, model, manifest, *, score=.001):
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval
    root = Path(dataset)
    audit = validate_dataset(root)
    metadata = read_manifest(manifest)
    if audit["dataset_sha256"] != metadata.get("dataset_sha256") or audit["classes"] != metadata["classes"]:
        raise ValueError("Held-out dataset does not match model manifest")
    detector = EquipmentDetector(model, manifest, allow_synthetic_smoke=audit["synthetic"])
    coco = COCO(str(root / "annotations/instances_test2017.json"))
    predictions=[]
    for image_id in coco.getImgIds():
        image=coco.loadImgs([image_id])[0]
        result=detector.detect(root/"test2017"/image["file_name"], min_confidence=score)
        for obj in result["detections"]:
            x,y,r,b=obj["box"]
            predictions.append({"image_id":image_id,"category_id":obj["class_id"]+1,
                                "bbox":[x,y,r-x,b-y],"score":obj["score"]})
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
    return {"model_sha256":sha256_file(model),"dataset_sha256":audit["dataset_sha256"],
            "test_images":len(coco.getImgIds()),"predictions":len(predictions),
            "minimum_score":score,"mAP_50_95":float(evaluator.stats[0]),
            "mAP_50":float(evaluator.stats[1]),"mAP_75":float(evaluator.stats[2]),
            "class_mAP_50_95":per_class,"review_required":True, "synthetic_smoke":audit["synthetic"]}


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",required=True,type=Path)
    parser.add_argument("--model",required=True,type=Path)
    parser.add_argument("--manifest",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    with args.output.open("x",encoding="utf-8") as output:
        json.dump(evaluate(args.dataset,args.model,args.manifest),output,indent=2)
