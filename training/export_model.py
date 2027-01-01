"""Export the reviewed YOLOX checkpoint using PyTorch's public ONNX API."""
import argparse
import inspect
from pathlib import Path


def export_graph(torch, model, input_tensor, destination):
    """Use the fixed raw output contract and a single, self-contained file."""
    options = dict(input_names=["images"], output_names=["output"], opset_version=11)
    available = inspect.signature(torch.onnx.export).parameters
    if "dynamo" in available:
        options["dynamo"] = False
    if "external_data" in available:
        options["external_data"] = False
    torch.onnx.export(model, input_tensor, str(destination), **options)


def validate_no_external_data(message, tensor_type):
    """Check all protobuf submessages, including tensors in nested graphs."""
    if isinstance(message, tensor_type) and (
            message.external_data or message.data_location == tensor_type.EXTERNAL):
        raise ValueError("ONNX external tensor data is not allowed")
    for field, value in message.ListFields():
        if field.message_type is not None:
            repeated = (field.is_repeated if hasattr(field, "is_repeated")
                        else field.label == field.LABEL_REPEATED)
            if repeated:
                for child in value:
                    validate_no_external_data(child, tensor_type)
            else:
                validate_no_external_data(value, tensor_type)


def export_checkpoint(experiment, checkpoint, destination):
    import onnx
    import torch
    from torch import nn
    from yolox.exp import get_exp
    from yolox.models.network_blocks import SiLU
    from yolox.utils import replace_module

    exp = get_exp(str(experiment), None)
    model = exp.get_model()
    state = torch.load(str(checkpoint), map_location="cpu", weights_only=True)
    model.load_state_dict(state["model"] if "model" in state else state)
    model.eval()
    model = replace_module(model, nn.SiLU, SiLU)
    model.head.decode_in_inference = False
    with torch.no_grad():
        export_graph(torch, model, torch.zeros(1, 3, *exp.test_size), destination)
    # Our manifest hashes a single file, so external tensor sidecars are forbidden.
    graph = onnx.load(str(destination), load_external_data=False)
    validate_no_external_data(graph, onnx.TensorProto)
    onnx.checker.check_model(graph, full_check=True)
    print(f"Validated self-contained ONNX: {destination}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export_checkpoint(args.experiment, args.checkpoint, args.output)
