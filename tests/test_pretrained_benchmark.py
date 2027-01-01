import unittest
from training.benchmark_pretrained import GroundingDetector, decode, timings, PROMPTS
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

    def test_latency(self):
        self.assertEqual(timings([1, 2, 3, 4]), {"median_seconds": 2.5, "p95_seconds": 4})


if __name__ == "__main__":
    unittest.main()
