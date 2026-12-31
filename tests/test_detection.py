import importlib.util
import math
import os
import tempfile
import unittest
from pathlib import Path

from sysadmin_toolkit.core import InputError
from sysadmin_toolkit.detection import (
    EquipmentDetector, decode_output, intersection_over_union,
    prepare_image, suppress, verify_model,
)

ROOT = Path(__file__).resolve().parents[1]
HAS_ARRAY = importlib.util.find_spec("numpy") is not None
HAS_PIL = importlib.util.find_spec("PIL") is not None
HAS_ORT = importlib.util.find_spec("onnxruntime") is not None


class DetectorCoreTests(unittest.TestCase):
    def test_disables_telemetry_before_session(self):
        from unittest.mock import Mock,patch
        from types import SimpleNamespace
        ort=Mock()
        ort.InferenceSession.return_value.get_inputs.return_value=[SimpleNamespace(shape=[1,3,416,416],type="tensor(float)",name="image")]
        ort.InferenceSession.return_value.get_outputs.return_value=[SimpleNamespace(shape=[1,3549,85],type="tensor(float)")]
        with patch.dict("sys.modules",{"onnxruntime":ort}),patch("sysadmin_toolkit.detection.verify_model",return_value=Path("demo.onnx")):
            EquipmentDetector("demo.onnx")
        names=[call[0] for call in ort.mock_calls]
        self.assertLess(names.index("disable_telemetry_events"),names.index("InferenceSession"))

    def test_bad_model(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "bad.onnx"
            model.write_bytes(b"not the model")
            with self.assertRaises(InputError):
                verify_model(model)

    def test_iou(self):
        self.assertAlmostEqual(intersection_over_union([0, 0, 10, 10], [5, 0, 15, 10]), 1/3)

    def test_overlapping_competing_labels_not_double_counted(self):
        a = dict(kind="keyboard", score=0.8, box=[0, 0, 100, 100])
        b = dict(kind="laptop", score=0.7, box=[1, 1, 101, 101])
        self.assertEqual(suppress([b, a], 0.45), [a])

    def test_separate_boxes_preserved(self):
        a = dict(kind="keyboard", score=0.8, box=[0, 0, 20, 20])
        b = dict(kind="keyboard", score=0.7, box=[100, 100, 120, 120])
        self.assertEqual(suppress([b, a], 0.45), [a, b])


@unittest.skipUnless(HAS_ARRAY, "optional numpy unavailable")
class DecodeTests(unittest.TestCase):
    def output(self, klass=63, objectness=0.9, probability=0.8):
        import numpy as np
        arr = np.zeros((1, 3549, 85), dtype=np.float32)
        row = arr[0, 53]  # grid (1, 1) at stride 8
        row[:5] = [1, 1, math.log(2), math.log(2), objectness]
        row[5 + klass] = probability
        return arr

    def test_decoded_box_and_score(self):
        result = decode_output(self.output(), (416, 416), 1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "laptop")
        self.assertEqual(result[0]["box"], [8, 8, 24, 24])
        self.assertAlmostEqual(result[0]["score"], 0.72)

    def test_unknown_class_ignored(self):
        self.assertEqual(decode_output(self.output(0), (416, 416), 1), [])

    def test_low_score_filtered(self):
        self.assertEqual(decode_output(self.output(objectness=0.3), (416, 416), 1), [])

    def test_scale_and_clip(self):
        result = decode_output(self.output(), (30, 30), 0.5)
        self.assertEqual(result[0]["box"], [16, 16, 30, 30])

    def test_invalid_shape(self):
        import numpy as np
        with self.assertRaises(InputError):
            decode_output(np.zeros((1, 2, 85)), (416, 416), 1)

    def test_invalid_threshold(self):
        with self.assertRaises(InputError):
            decode_output(self.output(), (416, 416), 1, min_confidence=float("nan"))

    def test_nonfinite_row_ignored(self):
        arr = self.output()
        arr[0, 53, 0] = float("nan")
        self.assertEqual(decode_output(arr, (416, 416), 1), [])


@unittest.skipUnless(HAS_ARRAY and HAS_PIL, "optional image dependencies unavailable")
class ImageTests(unittest.TestCase):
    def test_image_shape_bgr_padding(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "test.png"
            Image.new("RGB", (200, 100), (255, 0, 0)).save(p)
            data, dimensions, scale = prepare_image(p)
            self.assertEqual(data.shape, (1, 3, 416, 416))
            self.assertEqual(dimensions, (200, 100))
            self.assertAlmostEqual(scale, 2.08)
            self.assertEqual(list(data[0, :, 0, 0]), [0, 0, 255])
            self.assertEqual(list(data[0, :, 415, 0]), [114, 114, 114])


@unittest.skipUnless(HAS_ARRAY and HAS_PIL and HAS_ORT and os.getenv("SYSADMIN_YOLOX_MODEL"),
                     "optional official ONNX model not configured")
class RealModelTests(unittest.TestCase):
    def test_real_photo(self):
        result = EquipmentDetector(os.environ["SYSADMIN_YOLOX_MODEL"]).detect(
            ROOT / "examples" / "workspace-cc0.jpg")
        self.assertEqual(result["counts"], {"keyboard": 1, "mouse": 1})
        self.assertTrue(result["review_required"])
        self.assertTrue(all(x["score"] >= 0.5 for x in result["detections"]))


if __name__ == "__main__":
    unittest.main()
