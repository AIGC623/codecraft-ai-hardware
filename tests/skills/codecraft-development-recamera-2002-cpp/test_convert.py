import json

import convert_model


def _tools(tmp_path):
    root = tmp_path / "tpu"
    tools = root / "python/tools"
    tools.mkdir(parents=True)
    for name in convert_model.TOOLS:
        (tools / name).write_text("")
    return root


def _recipe(tmp_path, **overrides):
    recipe = {
        "model_name": "tiny",
        "input_name": "images",
        "input_layout": "NCHW",
        "input_shape": [1, 3, 64, 64],
        "color": "RGB",
        "mean": [0, 0, 0],
        "std": [255, 255, 255],
        "resize": {"mode": "letterbox", "pad_value": 114},
        "output_names": ["output0"],
        "input_num": 4,
    }
    recipe.update(overrides)
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe))
    return path


def test_convert_dry_run_builds_plan(tmp_path):
    root = _tools(tmp_path)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"not really onnx")
    calib = tmp_path / "calibration.txt"
    calib.write_text("a.jpg\n")
    out = tmp_path / "out"
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(_recipe(tmp_path)),
        "--quant", "i8", "--dataset", str(calib), "--out", str(out),
        "--tpu-mlir-root", str(root), "--dry-run",
    ])
    assert code == 0
    plan = json.loads((out / "conversion-plan.json").read_text())
    assert len(plan["commands"]) == 3
    transform = " ".join(plan["commands"][0])
    assert "--data_list" in plan["commands"][1] and "--dataset" not in plan["commands"][1]
    assert (out / "calibration-inputs.txt").read_text().strip() == str(tmp_path / "a.jpg")
    assert "--keep_aspect_ratio" in transform
    assert "--pad_value 114" in transform
    assert "--scale 0.0039215686" in transform
    deploy = " ".join(plan["commands"][2])
    assert "--quantize INT8" in deploy
    assert "--chip cv181x" in deploy
    args = convert_model.argparse.Namespace(quant="i8", onnx=onnx, dataset=calib, chip="cv181x",
                                            sample=tmp_path / "held.jpg", python="python", recipe=_recipe(tmp_path))
    transform, _, deploy = convert_model.build_commands(args, json.loads(args.recipe.read_text()), root, out)
    reference = transform[transform.index("--test_result") + 1]
    assert deploy[deploy.index("--test_reference") + 1] == reference


def test_convert_fp_skips_calibration(tmp_path):
    root = _tools(tmp_path)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"x")
    out = tmp_path / "out"
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(_recipe(tmp_path)),
        "--quant", "fp", "--out", str(out), "--tpu-mlir-root", str(root), "--dry-run",
    ])
    assert code == 0
    plan = json.loads((out / "conversion-plan.json").read_text())
    assert len(plan["commands"]) == 2
    assert "--quantize F16" in " ".join(plan["commands"][1])


def test_convert_i8_requires_dataset(tmp_path):
    root = _tools(tmp_path)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"x")
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(_recipe(tmp_path)),
        "--quant", "i8", "--out", str(tmp_path / "out"), "--tpu-mlir-root", str(root), "--dry-run",
    ])
    assert code == 2


def test_convert_rejects_non_empty_output(tmp_path):
    root = _tools(tmp_path)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"x")
    calib = tmp_path / "calibration.txt"
    calib.write_text("a.jpg\n")
    out = tmp_path / "out"
    out.mkdir()
    (out / "stale").write_text("x")
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(_recipe(tmp_path)),
        "--quant", "i8", "--dataset", str(calib), "--out", str(out),
        "--tpu-mlir-root", str(root), "--dry-run",
    ])
    assert code == 2


def test_convert_rejects_bad_recipe(tmp_path):
    root = _tools(tmp_path)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"x")
    bad = _recipe(tmp_path, input_layout="NHWC")
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(bad),
        "--quant", "fp", "--out", str(tmp_path / "out"), "--tpu-mlir-root", str(root), "--dry-run",
    ])
    assert code == 2


def test_convert_missing_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("TPU_MLIR_PATH", raising=False)
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"x")
    code = convert_model.main([
        "convert", "--onnx", str(onnx), "--recipe", str(_recipe(tmp_path)),
        "--quant", "fp", "--out", str(tmp_path / "out"),
        "--tpu-mlir-root", str(tmp_path / "nope"), "--dry-run",
    ])
    assert code == 2


def test_inspect_reads_onnx(tmp_path, monkeypatch):
    import sys
    import types

    class Dim:
        def __init__(self, value):
            self.dim_value = value
            self.dim_param = ""

    class TensorType:
        def __init__(self, shape):
            self.elem_type = 1
            self.shape = types.SimpleNamespace(dim=[Dim(value) for value in shape])

    class Value:
        def __init__(self, name, shape):
            self.name = name
            self.type = types.SimpleNamespace(tensor_type=TensorType(shape))

    graph = types.SimpleNamespace(
        input=[Value("x", [1, 3, 8, 8])],
        output=[Value("y", [1, 3, 8, 8])],
        node=[types.SimpleNamespace(op_type="Relu")],
    )
    model = types.SimpleNamespace(
        graph=graph,
        ir_version=8,
        opset_import=[types.SimpleNamespace(domain="", version=13)],
    )
    fake = types.ModuleType("onnx")
    fake.load = lambda path: model
    fake.checker = types.SimpleNamespace(check_model=lambda value: None)
    monkeypatch.setitem(sys.modules, "onnx", fake)

    path = tmp_path / "tiny.onnx"
    path.write_bytes(b"synthetic")
    report = tmp_path / "inspect.json"
    assert convert_model.main(["inspect", str(path), "--report", str(report)]) == 0
    data = json.loads(report.read_text())
    assert data["inputs"][0]["name"] == "x"
    assert data["operators"] == {"Relu": 1}