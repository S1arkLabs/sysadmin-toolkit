import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HAS_PIL = bool(importlib.util.find_spec("PIL"))
HAS_ONNX = all(importlib.util.find_spec(x) for x in ("onnx","onnxruntime","numpy","pycocotools","PIL"))


@unittest.skipUnless(HAS_PIL,"Pillow unavailable")
class DatasetTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        (self.root/"annotations").mkdir()
        for i,split in enumerate(("train","val","test")):
            directory=self.root/f"{split}2017";directory.mkdir()
            Image.new("RGB",(416,416),(20*i,100,200)).save(directory/"fixture.png")
            data={"images":[{"id":1,"file_name":"fixture.png","width":416,"height":416,
                             "creator":"Synthetic test","source_url":"urn:synthetic:test",
                             "source_group":f"synthetic-{split}","license_id":"CC0-1.0"}],
                  "categories":[{"id":1,"name":"printer"}],
                  "annotations":[{"id":1,"image_id":1,"category_id":1,"bbox":[24,24,16,16],
                                  "area":256,"iscrowd":0}]}
            self.annotation(split).write_text(json.dumps(data))
    def tearDown(self):
        self.temp.cleanup()
    def annotation(self,split):return self.root/"annotations"/f"instances_{split}2017.json"
    def change(self,split,fn):
        path=self.annotation(split);data=json.loads(path.read_text());fn(data);path.write_text(json.dumps(data))
    def test_valid_dataset_fingerprint(self):
        from sysadmin_toolkit.dataset import validate_dataset
        result=validate_dataset(self.root)
        self.assertEqual(result["classes"],["printer"])
        self.assertEqual(result["counts"]["test"]["objects"],{"printer":1})
        self.assertEqual(len(result["dataset_sha256"]),64)
        self.assertEqual(result,validate_dataset(self.root))
    def test_group_leakage(self):
        from sysadmin_toolkit.dataset import validate_dataset
        self.change("test",lambda x:x["images"][0].update(source_group="synthetic-train"))
        with self.assertRaisesRegex(ValueError,"group leakage"):validate_dataset(self.root)
    def test_duplicate_bytes(self):
        from sysadmin_toolkit.dataset import validate_dataset
        shutil.copyfile(self.root/"train2017"/"fixture.png",self.root/"test2017"/"fixture.png")
        with self.assertRaisesRegex(ValueError,"Duplicate"):validate_dataset(self.root)
    def test_reject_unlicensed(self):
        from sysadmin_toolkit.dataset import validate_dataset
        self.change("test",lambda x:x["images"][0].update(license_id="unknown"))
        with self.assertRaisesRegex(ValueError,"license"):validate_dataset(self.root)
    def test_invalid_box(self):
        from sysadmin_toolkit.dataset import validate_dataset
        self.change("test",lambda x:x["annotations"][0].update(bbox=[410,410,16,16]))
        with self.assertRaisesRegex(ValueError,"Bounding"):validate_dataset(self.root)
    def test_negative_review_required_and_cannot_have_annotations(self):
        from PIL import Image
        from sysadmin_toolkit.dataset import validate_dataset
        Image.new("RGB",(416,416),(200,20,10)).save(self.root/"test2017/negative.png")
        def add_negative(data):
            data["images"].append({**data["images"][0], "id":2, "file_name":"negative.png",
                                   "source_group":"negative-test"})
        self.change("test",add_negative)
        with self.assertRaisesRegex(ValueError,"explicit negative review"):
            validate_dataset(self.root)
        self.change("test",lambda x:x["images"][1].update(negative_reviewed=True))
        self.assertEqual(validate_dataset(self.root)["counts"]["test"]["negative_images"],1)
        self.change("test",lambda x:x["images"][0].update(negative_reviewed=True))
        with self.assertRaisesRegex(ValueError,"contains annotations"):
            validate_dataset(self.root)

    def test_path_escape(self):
        from sysadmin_toolkit.dataset import validate_dataset
        self.change("test",lambda x:x["images"][0].update(file_name="../train2017/fixture.png"))
        with self.assertRaisesRegex(ValueError,"outside"):validate_dataset(self.root)
    @unittest.skipUnless(HAS_ONNX,"optional ONNX/evaluation dependencies unavailable")
    def test_custom_onnx_inference_and_evaluation_fixture(self):
        # Constant output is a deterministic contract test, NOT a trained model.
        import numpy as np
        import onnx
        from onnx import helper,TensorProto,numpy_helper
        from sysadmin_toolkit.dataset import validate_dataset
        from sysadmin_toolkit.model_manifest import create_manifest,verify_custom_model
        from sysadmin_toolkit.detection import EquipmentDetector
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"training"))
        from evaluate import evaluate
        data=np.zeros((1,3549,6),dtype=np.float32)
        data[0,4*52+4]=[0,0,np.log(2),np.log(2),.99,.99]
        graph=helper.make_graph([helper.make_node("Constant",[],["output"],value=numpy_helper.from_array(data))],
            "test_constant", [helper.make_tensor_value_info("input",TensorProto.FLOAT,[1,3,416,416])],
            [helper.make_tensor_value_info("output",TensorProto.FLOAT,[1,3549,6])])
        model=helper.make_model(graph,opset_imports=[helper.make_opsetid("",13)],ir_version=9)
        model_path=self.root/"fixture.onnx";onnx.save(model,model_path)
        audit=validate_dataset(self.root);manifest=self.root/"manifest.json"
        manifest.write_text(json.dumps(create_manifest(model_path,"synthetic-contract-test",audit["classes"],dataset_sha256=audit["dataset_sha256"])))
        detector=EquipmentDetector(model_path,manifest)
        result=detector.detect(self.root/"test2017"/"fixture.png")
        self.assertEqual(result["counts"],{"printer":1})
        self.assertEqual(result["detections"][0]["class_id"],0)
        self.assertNotIn("coco_class_id",result["detections"][0])
        metrics=evaluate(self.root,model_path,manifest)
        self.assertAlmostEqual(metrics["mAP_50_95"],1.,places=5)
        self.assertEqual(metrics["operating_counts_iou50"], {"printer": {"tp": 1, "fp": 0, "fn": 0}})
        self.assertEqual(metrics["no_detection_images"],0)
        self.assertEqual(metrics["providers"],["CPUExecutionProvider"])
        self.assertGreaterEqual(metrics["median_seconds"],0)
        self.assertEqual(metrics["split"],"test")
        validation=evaluate(self.root,model_path,manifest,split="val")
        self.assertEqual(validation["split"],"val")
        self.assertIsNone(validation["test_images"])
        self.assertEqual(validation["evaluated_images"],1)
        with self.assertRaises(ValueError):
            evaluate(self.root,model_path,manifest,score=.7,operating_threshold=.5)
        model_path.write_bytes(model_path.read_bytes()+b"x")
        with self.assertRaises(ValueError):verify_custom_model(model_path,manifest)


if __name__=="__main__":unittest.main()
