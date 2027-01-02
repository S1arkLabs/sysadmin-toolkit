"""Synthetic import fixtures; no downloaded photographs or actual Open Images IDs."""
import csv
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from sysadmin_toolkit.openimages import convert, shortlist, UPSTREAM
from sysadmin_toolkit.model_manifest import sha256_file
from sysadmin_toolkit.dataset import validate_dataset


@unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow unavailable")
class ImportTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root/"output"
        self.review = self.root/"review.csv"
        self.mapping = self.root/"mapping.json"
        self.mapping.write_text(json.dumps({"/m/synthetic_laptop":"laptop"}))
        self.approved = []
        for i, (split, upstream) in enumerate(UPSTREAM.items(),1):
            directory=self.root/upstream; (directory/"images").mkdir(parents=True)
            ident=f"{i:016x}"
            file=directory/"images"/(ident+".jpg")
            Image.new("RGB",(80,60),(i*50,100,100)).save(file)
            self.approved.append(dict(image_id=ident,split=split,source_group=f"test-{split}",sha256=sha256_file(file),license_id="CC-BY-2.0",approved="yes"))
            self.write(directory/"metadata.csv",[dict(ImageID=ident,Author="Synthetic fixture",OriginalLandingURL="https://example.invalid/synthetic",License="https://creativecommons.org/licenses/by/2.0/",Title="Fixture")])
            self.write(directory/"boxes.csv",[dict(ImageID=ident,LabelName="/m/synthetic_laptop",Confidence="1",XMin="0.25",XMax="0.75",YMin="0.25",YMax="0.75",IsGroupOf="0",IsDepiction="0",IsInside="0")])
        self.write(self.review,self.approved)
    def tearDown(self): self.tmp.cleanup()
    def write(self,path,records):
        with path.open("w",encoding="utf-8",newline="") as handle:
            writer=csv.DictWriter(handle,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    def modify(self,path,key,value):
        with path.open(newline="",encoding="utf-8") as handle: records=list(csv.DictReader(handle))
        records[0][key]=value;self.write(path,records)
    def run_import(self): return convert(self.root,self.review,self.mapping,self.out)
    def test_complete_reproducible_export_and_attribution(self):
        audit=self.run_import()
        self.assertEqual(audit,validate_dataset(self.out))
        self.assertEqual(audit["classes"],["laptop"])
        self.assertEqual(audit["counts"]["val"]["objects"],{"laptop":1})
        data=json.loads((self.out/"annotations/instances_val2017.json").read_text())
        self.assertEqual(data["annotations"][0]["bbox"],[20,15,40,30])
        self.assertEqual(data["annotations"][0]["area"],1200)
        attribution=json.loads((self.out/"attribution.json").read_text())
        self.assertEqual(len(attribution["images"]),3)
        self.assertEqual(attribution["annotation_license"],"CC-BY-4.0")
        self.assertEqual(sha256_file(self.out/"val2017"/"0000000000000002.jpg"),self.approved[1]["sha256"])
        with self.assertRaisesRegex(ValueError,"new directory"): self.run_import()
        second=convert(self.root,self.review,self.mapping,self.root/"second")
        self.assertEqual(audit,second)
    def test_shortlist_is_deterministic_and_never_approved(self):
        first=self.root/"shortlist.csv"; second=self.root/"shortlist2.csv"
        result=shortlist(self.root,self.mapping,first,per_class=1)
        self.assertEqual(result,{"candidates":3,"approved":0,"by_split":{"train":1,"val":1,"test":1}})
        shortlist(self.root,self.mapping,second,per_class=1)
        self.assertEqual(first.read_bytes(),second.read_bytes())
        with first.open(newline="",encoding="utf-8") as handle:
            self.assertTrue(all(r["approved"]=="no" and not r["sha256"] and not r["source_group"] for r in csv.DictReader(handle)))
        with self.assertRaisesRegex(ValueError,"unapproved"):convert(self.root,first,self.mapping,self.out)

    def test_shortlist_selected_splits_without_training_metadata(self):
        shutil.rmtree(self.root / "train")
        result=shortlist(self.root,self.mapping,self.root/"heldout.csv",per_class=1,splits=("test","val"))
        self.assertEqual(result,{"candidates":2,"approved":0,"by_split":{"val":1,"test":1}})
        with self.assertRaisesRegex(ValueError,"distinct supported splits"):
            shortlist(self.root,self.mapping,self.root/"invalid.csv",splits=("val","val"))
        with self.assertRaisesRegex(ValueError,"distinct supported splits"):
            shortlist(self.root,self.mapping,self.root/"invalid.csv",splits=())

    def test_review_packet_uses_verified_metadata_and_exact_hash(self):
        from sysadmin_toolkit.review_packet import collect_candidates, make_packet
        candidate = self.root / "candidates.csv"
        shortlist(self.root, self.mapping, candidate)
        records = collect_candidates(self.root, candidate, self.mapping, offset=1, limit=1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["split"], "val")
        self.assertEqual(records[0]["sha256"], self.approved[1]["sha256"])
        self.assertEqual(records[0]["classes"], ["laptop"])
        self.assertTrue(records[0]["preview"] and records[0]["overlay"])
        packet = self.root / "packet.html"
        result = make_packet(self.root, candidate, self.mapping, packet)
        self.assertEqual(result["approved"], 0)
        self.assertIn("Content-Security-Policy", packet.read_text())
        self.assertIn("no people, private labels", packet.read_text())
        with self.assertRaises(FileExistsError):
            make_packet(self.root, candidate, self.mapping, packet)

    def test_review_packet_escapes_untrusted_metadata(self):
        from sysadmin_toolkit.review_packet import render_packet
        text = render_packet([{"creator": "</script><script>alert(1)</script>"}])
        self.assertNotIn("</script><script>alert(1)", text)
        self.assertIn(r"\u003c/script\u003e", text)

    def test_review_packet_rejects_missing_or_already_reviewed_candidates(self):
        from sysadmin_toolkit.review_packet import collect_candidates
        candidate = self.root / "candidates.csv"
        shortlist(self.root, self.mapping, candidate)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            collect_candidates(self.root, self.review, self.mapping)
        (self.root / "test/images/0000000000000003.jpg").unlink()
        with self.assertRaisesRegex(ValueError, "Missing or invalid candidate"):
            collect_candidates(self.root, candidate, self.mapping)

    def test_merge_approved_batches_and_reject_cross_batch_leakage(self):
        from sysadmin_toolkit.review_packet import merge_approved_batches
        a, b = self.root / "a.csv", self.root / "b.csv"
        self.write(a, self.approved[:1])
        self.write(b, self.approved[1:])
        output = self.root / "merged.csv"
        summary = merge_approved_batches([a, b], output)
        self.assertEqual(summary["approved"], 3)
        self.assertEqual(convert(self.root, output, self.mapping, self.out)["classes"], ["laptop"])
        self.approved[1]["source_group"] = self.approved[0]["source_group"]
        self.write(b, self.approved[1:])
        invalid = self.root / "invalid.csv"
        with self.assertRaisesRegex(ValueError, "crosses splits"):
            merge_approved_batches([a, b], invalid)
        self.assertFalse(invalid.exists())

    def test_exact_mapping_resolver_never_guesses_equivalent_classes(self):
        from scripts.make_openimages_mapping import resolve_mapping
        path = self.root / "classes.csv"
        path.write_text("/m/test_chair,Chair\n/m/test_tv,Television\n/m/test_monitor,Computer monitor\n")
        self.assertEqual(resolve_mapping(path, ["chair", "monitor"]),
                         {"/m/test_chair": "chair", "/m/test_monitor": "monitor"})
        path.write_text("/m/test_tv,Television\n")
        with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
            resolve_mapping(path, ["monitor"])
        path.write_text("/m/a,Computer monitor\n/m/b,Computer monitor\n")
        with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
            resolve_mapping(path, ["monitor"])

    def test_unapproved_is_rejected(self):
        self.modify(self.review,"approved","no")
        with self.assertRaisesRegex(ValueError,"unapproved"):self.run_import()
        self.assertFalse(self.out.exists())
    def test_heldout_review_and_export_still_rejects_training_by_default(self):
        self.write(self.review,self.approved[1:])
        with self.assertRaisesRegex(ValueError,"Every split"):
            self.run_import()
        audit=convert(self.root,self.review,self.mapping,self.out,heldout_only=True)
        self.assertEqual(set(audit["counts"]),{"val","test"})
        self.assertEqual(audit,validate_dataset(self.out,heldout_only=True))
        with self.assertRaisesRegex(ValueError,"train annotations"):
            validate_dataset(self.out)
        from sysadmin_toolkit.review_packet import merge_approved_batches
        result=merge_approved_batches([self.review],self.root/"heldout-merged.csv",heldout_only=True)
        self.assertEqual(result["approved"],2)
        self.assertEqual(result["by_split"],{"val":1,"test":1})

    def test_explicit_negative_review_round_trip(self):
        from PIL import Image
        from sysadmin_toolkit.review_packet import collect_candidates, merge_approved_batches
        identity = "00000000000000ff"
        directory = self.root / "test"
        photo = directory / "images" / (identity + ".jpg")
        Image.new("RGB", (80, 60), (3, 5, 7)).save(photo)
        with (directory / "metadata.csv").open("a", encoding="utf-8") as handle:
            handle.write(f"{identity},Synthetic negative,https://example.invalid/negative,https://creativecommons.org/licenses/by/2.0/,Fixture\n")
        negative = dict(image_id=identity, split="test", source_group="negative-test",
                        sha256=sha256_file(photo), license_id="CC-BY-2.0", approved="yes", negative="yes", negative_classes="laptop")
        positive = [{**r, "negative": "no", "negative_classes": ""} for r in self.approved]
        self.write(self.review, positive + [negative])
        candidate = self.root / "negative.csv"
        self.write(candidate, [{**negative, "approved":"no", "source_group":"", "sha256":""}])
        packet = collect_candidates(self.root, candidate, self.mapping)
        self.assertTrue(packet[0]["negative"])
        self.assertEqual(packet[0]["classes"], [])
        self.assertEqual(packet[0]["negative_classes"], ["laptop"])
        merged = self.root / "merged.csv"
        merge_approved_batches([self.review], merged)
        audit = convert(self.root, merged, self.mapping, self.out)
        self.assertEqual(audit["counts"]["test"]["negative_images"], 1)
        data = json.loads((self.out/"annotations/instances_test2017.json").read_text())
        self.assertTrue(data["images"][1]["negative_reviewed"])
        self.assertEqual(len(data["annotations"]), 1)
        self.mapping.write_text(json.dumps({"/m/synthetic_laptop":"laptop","/m/synthetic_mouse":"mouse"}))
        with self.assertRaisesRegex(ValueError, "class list differs"):
            convert(self.root, merged, self.mapping, self.root/"changed")

    def test_negative_cannot_discard_known_target_box(self):
        self.write(self.review, [{**r, "negative": "yes" if r["split"] == "test" else "no", "negative_classes": "laptop"} for r in self.approved])
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.run_import()
        self.assertFalse(self.out.exists())

    def test_missing_boxes_do_not_imply_negative(self):
        path = self.root / "test/boxes.csv"
        path.write_text(path.read_text().splitlines()[0] + "\n")
        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            self.run_import()

    def test_license_evidence_preserved_in_merge_and_attribution(self):
        from sysadmin_toolkit.review_packet import merge_approved_batches
        evidence = "https://example.invalid/independent-license"
        self.write(self.review, [{**r, "license_evidence_url":evidence} for r in self.approved])
        merged = self.root / "evidence-merged.csv"
        merge_approved_batches([self.review], merged)
        convert(self.root, merged, self.mapping, self.out)
        data = json.loads((self.out/"attribution.json").read_text())
        self.assertTrue(all(i["license_evidence_url"] == evidence for i in data["images"]))

    def test_invalid_license_evidence_rejected(self):
        for evidence in ("javascript:alert(1)", "https://user:pass@example.invalid/",
                         "https://example.invalid/ bad", "https:example.invalid", "=1+1"):
            with self.subTest(evidence=evidence):
                self.write(self.review, [{**r, "license_evidence_url":evidence} for r in self.approved])
                with self.assertRaisesRegex(ValueError, "evidence URL"):
                    self.run_import()
                self.assertFalse(self.out.exists())

    def test_hash_mismatch(self):
        self.modify(self.review,"sha256","a"*64)
        with self.assertRaisesRegex(ValueError,"SHA-256 mismatch"):self.run_import()
        self.assertFalse(self.out.exists())
    def test_metadata_license_mismatch(self):
        self.modify(self.root/"test/metadata.csv","License","https://creativecommons.org/licenses/by-nc/2.0/")
        with self.assertRaisesRegex(ValueError,"unlicensed"):self.run_import()
        self.assertFalse(self.out.exists())
    def test_source_group_leakage(self):
        self.approved[2]["source_group"]=self.approved[0]["source_group"];self.write(self.review,self.approved)
        with self.assertRaisesRegex(ValueError,"crosses splits"):self.run_import()
    def test_target_group_rejected_instead_of_silently_removed(self):
        self.modify(self.root/"test/boxes.csv","IsGroupOf","1")
        with self.assertRaisesRegex(ValueError,"unsupported target"):self.run_import()
        self.assertFalse(self.out.exists())
    def test_invalid_box(self):
        self.modify(self.root/"test/boxes.csv","XMax","nan")
        with self.assertRaisesRegex(ValueError,"normalized bounding box"):self.run_import()
    def test_duplicate_mapping_rejected(self):
        self.mapping.write_text('{"/m/synthetic_laptop":"laptop","/m/synthetic_laptop":"desk"}')
        with self.assertRaisesRegex(ValueError,"Duplicate class mapping"):self.run_import()
    def test_unapproved_images_are_not_copied(self):
        from PIL import Image
        Image.new("RGB",(80,60),"red").save(self.root/"train/images/ffffffffffffffff.jpg")
        self.run_import()
        self.assertEqual(len(list((self.out/"train2017").iterdir())),1)

if __name__ == "__main__": unittest.main()
