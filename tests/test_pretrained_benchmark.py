import unittest
import importlib.util
import json
from training.benchmark_pretrained import GroundingDetector, evaluate, decode, timings, PROMPTS, prompt_spans, token_spans, choose_labels, operating_counts
from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.model_manifest import CUSTOM_KINDS
from tempfile import TemporaryDirectory
from pathlib import Path


class PretrainedBenchmarkTests(unittest.TestCase):
    def test_prompts_cover_taxonomy(self):
        self.assertEqual(set(PROMPTS), set(CUSTOM_KINDS))
        self.assertTrue(all(v == v.lower() and v.endswith(".") for v in PROMPTS.values()))

    def test_clip_nms_invalid_and_threshold(self):
        result = decode([[.5,.5,1.4,.4], [.5,.5,1.4,.4], [.5,.5,-1,.3],
                         [.2,.2,.1,.1], [float("nan"),.2,.1,.1]],
                        [.9,.8,.99,.1,.9], 100, 200, threshold=.25)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["box"], [0.,60.,100.,140.])
        self.assertEqual(result[0]["score"], .9)

    def test_invalid_threshold_and_shape(self):
        for threshold in (0, -1, float("nan"), 1.1):
            with self.assertRaises(InputError):
                decode([], [], 100, 100, threshold=threshold)
        with self.assertRaises(InputError):
            decode([[.5,.5,.5,.5]], [], 100, 100, threshold=.5)

    def test_missing_model_fails_before_importing_torch(self):
        with TemporaryDirectory() as root:
            with self.assertRaisesRegex(InputError, "Missing pinned snapshot"):
                GroundingDetector(Path(root), "cpu")

    def test_caption_alignment(self):
        caption, spans = prompt_spans(["mouse", "chair"])
        self.assertEqual(caption, "computer mouse. chair.")
        self.assertEqual(token_spans([(0,0),(0,8),(9,14),(14,15),(16,21),(21,22),(0,0)], spans),
                         {"mouse":[1,2], "chair":[4]})
        with self.assertRaises(InputError):
            token_spans([(0,0)], spans)
        with self.assertRaises(InputError):
            prompt_spans(["chair","chair"])

    def test_best_class_and_margin(self):
        first, second = choose_labels([[.8,.4],[.1,float("nan")]], ["mouse","chair"])
        self.assertEqual(first, ("mouse",.8,.4))
        self.assertIsNone(second)

    def test_operating_point_counts_duplicate_and_misclassification(self):
        gt = [{"kind":"mouse","box":[0,0,10,10]}, {"kind":"chair","box":[20,20,30,30]}]
        predictions = [{"kind":"mouse","box":[0,0,10,10],"score":.9},
                       {"kind":"mouse","box":[0,0,10,10],"score":.8},
                       {"kind":"mouse","box":[20,20,30,30],"score":.7},
                       {"kind":"chair","box":[20,20,30,30],"score":.49}]
        self.assertEqual(operating_counts(gt,predictions,["mouse","chair"],.5),
                         {"mouse":{"tp":1,"fp":2,"fn":0},"chair":{"tp":0,"fp":0,"fn":1}})

    @unittest.skipUnless(all(importlib.util.find_spec(m) for m in ("PIL", "pycocotools")), "optional evaluation dependencies unavailable")
    def test_heldout_evaluation_contract(self):
        from PIL import Image
        from sysadmin_toolkit.duplicate_audit import scan
        class FixtureDetector:
            provenance = {}
            def detect(self, path, classes, threshold):
                return [{"kind":"mouse","score":.9,"box":[4,4,12,12]}]
        with TemporaryDirectory() as temp:
            root=Path(temp); (root/"annotations").mkdir()
            for i,split in enumerate(("val","test")):
                folder=root/f"{split}2017"; folder.mkdir()
                Image.new("RGB",(24,24),(i*100,10,20)).save(folder/"fixture.png")
                data={"images":[{"id":1,"file_name":"fixture.png","width":24,"height":24,"license_id":"CC0-1.0","creator":"Synthetic","source_url":"urn:synthetic:fixture","source_group":split}],
                      "categories":[{"id":1,"name":"mouse"}],
                      "annotations":[{"id":1,"image_id":1,"category_id":1,"bbox":[4,4,8,8],"area":64,"iscrowd":0}]}
                (root/"annotations"/f"instances_{split}2017.json").write_text(json.dumps(data))
            report=scan(root,heldout_only=True)
            review={"schema":1,"dataset_sha256":report["dataset_sha256"],"distinct":[{"id":p["id"],"reason":"Independent synthetic fixture"} for p in report["pairs"]]}
            metrics=evaluate(root,FixtureDetector(),heldout_only=True,synthetic_smoke=True,duplicate_review=review,split="val")
            self.assertTrue(metrics["heldout_only"])
            self.assertEqual(metrics["evaluated_images"],1)
            self.assertIsNone(metrics["negative_alert_rate"])
            self.assertEqual(metrics["operating_counts_iou50"],{"mouse":{"tp":1,"fp":0,"fn":0}})
            self.assertAlmostEqual(metrics["mAP_50_95"],1.)
            data_path = root/"annotations/instances_val2017.json"
            data = json.loads(data_path.read_text())
            Image.new("RGB",(24,24),(120,80,40)).save(root/"val2017/negative.png")
            data["images"].append({**data["images"][0], "id":2, "file_name":"negative.png",
                                    "source_group":"negative", "negative_reviewed":True})
            data_path.write_text(json.dumps(data))
            report=scan(root,heldout_only=True)
            review={"schema":1,"dataset_sha256":report["dataset_sha256"],"distinct":[{"id":p["id"],"reason":"Independent synthetic fixture"} for p in report["pairs"]]}
            metrics=evaluate(root,FixtureDetector(),heldout_only=True,synthetic_smoke=True,duplicate_review=review,split="val")
            self.assertEqual(metrics["negative_images"],1)
            self.assertEqual(metrics["negative_alert_images"],1)
            self.assertEqual(metrics["negative_alert_rate"],1.)
            self.assertEqual(metrics["operating_counts_iou50"]["mouse"]["fp"],1)

    def test_latency(self):
        self.assertEqual(timings([1, 2, 3, 4]), {"median_seconds": 2.5, "p95_seconds": 4})


if __name__ == "__main__":
    unittest.main()
