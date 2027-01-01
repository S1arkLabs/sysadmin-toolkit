"""Run authorized GPU training of custom inventory classes in a Kaggle Notebook."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sysadmin_toolkit.dataset import validate_dataset
from sysadmin_toolkit.duplicate_audit import scan, verify_review
from sysadmin_toolkit.model_manifest import create_manifest, read_manifest
from training.evaluate import evaluate

UPSTREAM_COMMIT="6ddff4824372906469a7fae2dc3206c7aa4bbaee"


def select_checkpoint(directory: Path, *, synthetic_smoke: bool) -> Path:
    """Only smoke tests may export the last epoch when validation never improves."""
    best = directory / "best_ckpt.pth"
    if best.is_file():
        return best
    final = directory / "last_epoch_ckpt.pth"
    if synthetic_smoke and final.is_file():
        return final
    raise RuntimeError("Training did not produce a validation-selected checkpoint")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",required=True,type=Path)
    parser.add_argument("--yolox",required=True,type=Path,help="Checked-out pinned upstream YOLOX")
    parser.add_argument("--output",required=True,type=Path,help="New output directory")
    parser.add_argument("--epochs",type=int,default=50)
    parser.add_argument("--batch-size",type=int,default=16)
    parser.add_argument("--synthetic-smoke",action="store_true",help="Permit only a marked synthetic smoke dataset; never deploy its model")
    parser.add_argument("--checkpoint",type=Path,help="Optional independently trusted upstream transfer-learning checkpoint")
    parser.add_argument("--duplicate-review",type=Path,help="Private resolution of cross-split similarity candidates")
    parser.add_argument("--duplicate-max-comparisons",type=int,default=2_000_000)
    parser.add_argument("--duplicate-max-pairs",type=int,default=5000)
    args=parser.parse_args()
    if not 3<=args.epochs<=300 or not 1<=args.batch_size<=128:
        parser.error("epochs must be 3–300 and batch size 1–128")
    repo=args.yolox.resolve()
    commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=repo,text=True).strip()
    if commit!=UPSTREAM_COMMIT:
        raise SystemExit("Unverified YOLOX commit: use pinned upstream source")
    if subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],cwd=repo,text=True).strip():
        raise SystemExit("Upstream tracked source has modifications")
    dataset=args.dataset.resolve()
    audit=validate_dataset(dataset)
    if audit["synthetic"] != args.synthetic_smoke:
        raise SystemExit("Synthetic datasets require --synthetic-smoke; real datasets must not use it")
    duplicate_report=scan(dataset,max_comparisons=args.duplicate_max_comparisons,max_pairs=args.duplicate_max_pairs)
    if duplicate_report["dataset_sha256"]!=audit["dataset_sha256"]:
        raise SystemExit("Dataset changed during preflight")
    duplicate_review=json.loads(args.duplicate_review.read_text(encoding="utf-8")) if args.duplicate_review else None
    verify_review(duplicate_report,duplicate_review)
    try:
        import torch
    except ImportError as exc:
        raise SystemExit("PyTorch unavailable: use the prepared GPU environment") from exc
    if not torch.cuda.is_available():
        raise SystemExit("GPU unavailable: select an accelerator in Kaggle")
    output=args.output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    (output/"dataset-audit.json").write_text(json.dumps(audit,indent=2),encoding="utf-8")
    (output/"duplicate-audit.json").write_text(json.dumps(duplicate_report,indent=2),encoding="utf-8")
    if duplicate_review is not None:
        (output/"duplicate-review.json").write_text(json.dumps(duplicate_review,indent=2),encoding="utf-8")
    env=dict(os.environ,PYTHONUNBUFFERED="1",INVENTORY_DATASET=str(dataset),INVENTORY_NUM_CLASSES=str(len(audit["classes"])),
             INVENTORY_TRAIN_OUTPUT=str(output/"checkpoints"),INVENTORY_EPOCHS=str(args.epochs))
    exp=str(ROOT/"training/yolox_inventory_exp.py")
    train=[sys.executable,str(repo/"tools/train.py"),"-f",exp,"-d","1","-b",str(args.batch_size),"--fp16"]
    if args.checkpoint:
        train.extend(["-c",str(args.checkpoint.resolve())])
    start=time.monotonic()
    subprocess.run(train,cwd=repo,env=env,check=True)
    checkpoint=select_checkpoint(output/"checkpoints"/"s1ark-inventory", synthetic_smoke=args.synthetic_smoke)
    print(f"Export checkpoint: {checkpoint.name}", flush=True)
    model=output/"inventory.onnx"
    subprocess.run([sys.executable,str(ROOT/"training/export_model.py"),"--experiment",exp,
                    "--checkpoint",str(checkpoint),"--output",str(model)],cwd=repo,env=env,check=True)
    manifest=output/"manifest.json"
    payload=create_manifest(model,"s1ark-inventory-yolox-tiny",audit["classes"],dataset_sha256=audit["dataset_sha256"])
    payload.update(synthetic_smoke=args.synthetic_smoke, export_checkpoint=checkpoint.name, duplicate_scan_algorithm=duplicate_report["algorithm"],duplicate_scan_threshold=duplicate_report["threshold"],
                   duplicate_candidates=len(duplicate_report["pairs"]),upstream_commit=commit,epochs=args.epochs,batch_size=args.batch_size,seed=42,
                   elapsed_seconds=round(time.monotonic()-start,1),torch_version=str(torch.__version__))
    manifest.write_text(json.dumps(payload,indent=2),encoding="utf-8")
    read_manifest(manifest)
    metrics=evaluate(dataset,model,manifest)
    (output/"metrics.json").write_text(json.dumps(metrics,indent=2),encoding="utf-8")
    print("Training and held-out evaluation complete. Review metrics before using the model.")


if __name__=="__main__":
    main()
