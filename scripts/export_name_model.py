"""Export a Hugging Face name model to ONNX, quantised to 8 bits, for app.privacy.names.

The worker then runs it with onnxruntime alone: no torch (0.7 GB) and a model a quarter
of the size (weights stored as int8). Used by the Dockerfile at build time; the accuracy
cost is measured with scripts/eval_name_detection.py (see docs/plans/agent-reliability.md,
phase 10).

Needs the ``name-export`` dependency group (torch, transformers, onnx, onnxruntime):

    uv run --group name-export python scripts/export_name_model.py MODEL REVISION OUT_DIR

OUT_DIR receives ``model.onnx``, ``tokenizer.json`` and ``labels.json`` (id -> label).
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path


def export(model_id: str, revision: str, out: Path) -> None:
    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision)
    model = AutoModelForTokenClassification.from_pretrained(model_id, revision=revision)
    model.eval()
    out.mkdir(parents=True, exist_ok=True)
    sample = tokenizer("Mteja Wanjiku Kamau alilipa ada jana.", return_tensors="pt")
    with tempfile.TemporaryDirectory() as scratch:
        full = Path(scratch) / "model.onnx"
        torch.onnx.export(
            model,
            (sample["input_ids"], sample["attention_mask"]),
            str(full),
            input_names=["input_ids", "attention_mask"],
            output_names=["logits"],
            dynamic_axes={
                "input_ids": {0: "batch", 1: "tokens"},
                "attention_mask": {0: "batch", 1: "tokens"},
                "logits": {0: "batch", 1: "tokens"},
            },
            opset_version=17,
            dynamo=False,
        )
        quantize_dynamic(str(full), str(out / "model.onnx"), weight_type=QuantType.QInt8)
    tokenizer.backend_tokenizer.save(str(out / "tokenizer.json"))
    labels = {int(i): label for i, label in model.config.id2label.items()}
    (out / "labels.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("revision")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    export(args.model, args.revision, args.out)
    size = sum(f.stat().st_size for f in args.out.iterdir()) / 1e6
    print(f"exported {args.model}@{args.revision[:8]} to {args.out} ({size:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
