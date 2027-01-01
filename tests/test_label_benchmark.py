"""Tests for the benchmark evaluator itself, not assertions about trained ML accuracy."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from training.benchmark_labels import compare,generate,summarize,FIELDS


class BenchmarkTests(unittest.TestCase):
    def test_scoring_distinguishes_abstention_wrong_and_conflict(self):
        for expected,observed,status in (
            ("DEMO-1","demo-1","exact"),("","","correct_empty"),
            ("DEMO-1","","abstained"),("DEMO-1","DEMO-2","wrong"),
            ("","DEMO-1","false_positive"),(["A","B"],["A"],"partial"),
            (["A","B"],["B","A"],"exact"),(["A"],["A","B"],"wrong")):
            with self.subTest(expected=expected,observed=observed):
                self.assertEqual(compare(expected,observed),status)

    def test_aggregate_preserves_absence_and_safety_counts(self):
        rows=[{"fields":dict.fromkeys(FIELDS,"exact"),"condition":"clean","seconds":1.0,
               "secret_leak":False,"unsafe_single_serial":False,"missing_review_flag":False},
              {"fields":dict.fromkeys(FIELDS,"correct_empty"),"condition":"special","seconds":2.0,
               "secret_leak":True,"unsafe_single_serial":True,"missing_review_flag":True}]
        result=summarize(rows)
        self.assertEqual(result["field_counts"]["exact"],len(FIELDS))
        self.assertEqual(result["field_counts"]["correct_empty"],len(FIELDS))
        self.assertEqual(result["latency_seconds"],{"median":1.5,"p95":2.0})
        self.assertTrue(all(v==1 for v in result["safety"].values()))

    @unittest.skipUnless(importlib.util.find_spec("PIL"),"Pillow unavailable")
    def test_synthetic_fixture_reproducibility(self):
        from PIL import ImageFont
        try: font=ImageFont.truetype("DejaVuSans.ttf",36)
        except OSError: self.skipTest("DejaVu Sans font unavailable")
        with tempfile.TemporaryDirectory() as first,tempfile.TemporaryDirectory() as second:
            a=list(generate(Path(first),font.path,True))
            b=list(generate(Path(second),font.path,True))
            self.assertEqual(len(a),13)
            for x,y in zip(a,b):
                self.assertEqual((x[0],x[1],x[3]),(y[0],y[1],y[3]))
                self.assertEqual(x[2].read_bytes(),y[2].read_bytes())

    @unittest.skipUnless(importlib.util.find_spec("PIL"),"Pillow unavailable")
    def test_russian_dataset_is_distinct_and_synthetic(self):
        from PIL import ImageFont
        try: font=ImageFont.truetype("DejaVuSans.ttf",36)
        except OSError: self.skipTest("DejaVu Sans font unavailable")
        with tempfile.TemporaryDirectory() as directory:
            cases=list(generate(directory,font.path,True,"ru"))
            self.assertEqual(len(cases),11)
            self.assertTrue(all(case[0].startswith("ru-") for case in cases))
            self.assertEqual(cases[0][3]["asset_id"],"00012345")
            self.assertEqual(cases[0][3]["manufacturer"],"Пример")


if __name__=="__main__":
    unittest.main()
