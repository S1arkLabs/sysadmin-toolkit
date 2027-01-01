"""The exporter uses the public, version-aware torch.onnx.export contract."""
from pathlib import Path
from types import SimpleNamespace
import unittest

from training.export_model import export_graph, validate_no_external_data
import importlib.util


class ExportTests(unittest.TestCase):
    def test_modern_exporter_disables_dynamo_and_external_weights(self):
        calls = []

        def export(model, args, f, *, input_names, output_names, opset_version,
                   dynamo=True, external_data=True):
            calls.append((model, args, f, input_names, output_names, opset_version,
                          dynamo, external_data))

        torch = SimpleNamespace(onnx=SimpleNamespace(export=export))
        export_graph(torch, "model", "input", Path("inventory.onnx"))
        self.assertEqual(calls, [("model", "input", "inventory.onnx", ["images"],
                                 ["output"], 11, False, False)])

    def test_older_exporter_without_new_options(self):
        calls = []

        def export(model, args, f, *, input_names, output_names, opset_version):
            calls.append((input_names, output_names, opset_version))

        torch = SimpleNamespace(onnx=SimpleNamespace(export=export))
        export_graph(torch, "model", "input", Path("inventory.onnx"))
        self.assertEqual(calls, [(["images"], ["output"], 11)])


    @unittest.skipUnless(importlib.util.find_spec("onnx"), "ONNX unavailable")
    def test_external_tensor_rejected_even_in_graph(self):
        import onnx
        from onnx import helper, TensorProto
        tensor = helper.make_tensor("weight", TensorProto.FLOAT, [1], [1.0])
        graph = helper.make_graph([], "test", [], [], [tensor])
        model = helper.make_model(graph)
        validate_no_external_data(model, TensorProto)
        entry = model.graph.initializer[0].external_data.add()
        entry.key, entry.value = "location", "weights.bin"
        model.graph.initializer[0].data_location = TensorProto.EXTERNAL
        with self.assertRaisesRegex(ValueError, "external tensor"):
            validate_no_external_data(model, TensorProto)
