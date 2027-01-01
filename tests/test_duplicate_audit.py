"""Synthetic perceptual leakage tests; no actual equipment or personally identifying images."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from sysadmin_toolkit.duplicate_audit import bands, difference_hash, scan, verify_review, pair_id


@unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow unavailable")
class DuplicateTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image,ImageDraw
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        (self.root/"annotations").mkdir()
        base=Image.new("RGB",(160,120),"white");draw=ImageDraw.Draw(base)
        draw.rectangle((30,25,120,90),fill="gray");draw.rectangle((50,40,86,80),fill="black")
        # Same pixels at different resolutions, with different encoding; SHA hashes differ.
        for split,image in (("train",base),("val",base.resize((320,240))),
                             ("test",Image.new("RGB",(160,120),"black"))):
            directory=self.root/f"{split}2017";directory.mkdir()
            image.save(directory/"sample.jpg",quality=80 if split=="val" else 95)
            data={"images":[{"id":1,"file_name":"sample.jpg","width":image.width,"height":image.height,
                "license_id":"CC0-1.0","creator":"Synthetic","source_url":"urn:synthetic","source_group":split}],
                "categories":[{"id":1,"name":"monitor"}],
                "annotations":[{"id":1,"image_id":1,"category_id":1,"bbox":[10,10,40,40],"area":1600,"iscrowd":0}]}
            (self.root/"annotations"/f"instances_{split}2017.json").write_text(json.dumps(data))
    def tearDown(self): self.tmp.cleanup()
    def test_resize_and_jpeg_are_review_candidates(self):
        report=scan(self.root)
        self.assertTrue(report["complete"])
        pair=next(p for p in report["pairs"] if p["first"]=="train2017/sample.jpg" and p["second"]=="val2017/sample.jpg")
        self.assertLessEqual(pair["distance"],4)
        self.assertEqual(report,scan(self.root))
        self.assertEqual(pair["id"],pair_id(pair["second"],pair["first"]))
    def test_heldout_scan_rejects_training_and_has_separate_fingerprint(self):
        from sysadmin_toolkit.dataset import validate_dataset
        import shutil
        full=scan(self.root)
        with self.assertRaisesRegex(ValueError,"must not contain a training split"):
            scan(self.root,heldout_only=True)
        shutil.rmtree(self.root/"train2017")
        (self.root/"annotations/instances_train2017.json").unlink()
        heldout=scan(self.root,heldout_only=True)
        self.assertTrue(heldout["complete"])
        self.assertNotEqual(full["dataset_sha256"],heldout["dataset_sha256"])
        self.assertEqual(heldout["dataset_sha256"],validate_dataset(self.root,heldout_only=True)["dataset_sha256"])
        with self.assertRaisesRegex(ValueError,"train annotations"):
            scan(self.root)

    def test_review_gate_is_bound_to_dataset_and_all_pairs(self):
        report=scan(self.root)
        with self.assertRaisesRegex(ValueError,"review required"):verify_review(report)
        review={"schema":1,"dataset_sha256":report["dataset_sha256"],"distinct":[{"id":p["id"],"reason":"Fixture only"} for p in report["pairs"]]}
        verify_review(report,review)
        with self.assertRaisesRegex(ValueError,"stale"):verify_review(report,{**review,"dataset_sha256":"0"*64})
        with self.assertRaisesRegex(ValueError,"every"):verify_review(report,{**review,"distinct":[]})
        with self.assertRaisesRegex(ValueError,"reason"):verify_review(report,{**review,"distinct":[{"id":report["pairs"][0]["id"],"reason":""}]})
    def test_incomplete_scan_cannot_be_approved(self):
        from PIL import Image
        with Image.open(self.root/"train2017/sample.jpg") as image:
            image.resize((480,360)).save(self.root/"test2017/sample.jpg",quality=88)
        file=self.root/"annotations/instances_test2017.json"
        data=json.loads(file.read_text());data["images"][0].update(width=480,height=360);file.write_text(json.dumps(data))
        report=scan(self.root,max_comparisons=1)
        self.assertFalse(report["complete"])
        self.assertTrue(report["requires_review"])
        with self.assertRaisesRegex(ValueError,"incomplete"):verify_review(report)
    def test_band_index_preserves_all_four_bit_neighbors(self):
        original=0x5E87F92C0145D29E
        changed=original ^ (1<<0) ^ (1<<13) ^ (1<<26) ^ (1<<39)
        self.assertTrue(set(bands(original)) & set(bands(changed)))
    def test_same_split_not_reported(self):
        from PIL import Image
        with Image.open(self.root/"train2017/sample.jpg") as image:
            image.resize((240,180)).save(self.root/"train2017/second.jpg",quality=85)
        file=self.root/"annotations/instances_train2017.json"
        data=json.loads(file.read_text());data["images"].append({**data["images"][0],"id":2,"file_name":"second.jpg","width":240,"height":180})
        data["annotations"].append({**data["annotations"][0],"id":2,"image_id":2});file.write_text(json.dumps(data))
        report=scan(self.root)
        self.assertTrue(any("second.jpg" in p["first"] for p in report["pairs"]))
        self.assertTrue(all(p["first"].split("/")[0]!=p["second"].split("/")[0] for p in report["pairs"]))

if __name__=="__main__":unittest.main()
