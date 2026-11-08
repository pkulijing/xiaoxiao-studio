"""Breeze worker 只封装上游原生 CLI，并拒绝覆盖音频。"""

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture
def worker():
    path = Path(__file__).resolve().parents[1] / "scripts/audio_breeze_worker.py"
    spec = importlib.util.spec_from_file_location("audio_breeze_worker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_breeze_native_cli_preserves_design_and_clone_arguments(worker, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "infer.py").write_text("")
    request = {
        "model_root": str(tmp_path / "model"),
        "output": str(tmp_path / "out.wav"),
        "text": "你好",
        "instruct": "成熟女声",
        "seed": 42,
    }
    args = worker.build_command(request, source)
    assert args[1:3] == [str(source / "infer.py"), request["model_root"]]
    assert args[args.index("--text") + 1] == "你好"
    assert args[args.index("--instruction") + 1] == "成熟女声"
    assert args[args.index("--cfg-scale") + 1] == "4"
    assert "--fast-all" not in args
    request.update(reference=str(tmp_path / "ref.wav"), reference_text="原台词")
    args = worker.build_command(request, source)
    assert args[args.index("--ref-text") + 1] == "原台词"


def test_breeze_refuses_existing_output_and_unpaired_reference(worker, tmp_path):
    source = tmp_path
    (source / "infer.py").write_text("")
    request = {"model_root": str(tmp_path), "output": str(tmp_path / "out.wav"), "text": "hello"}
    Path(request["output"]).write_bytes(b"original")
    with pytest.raises(FileExistsError):
        worker.build_command(request, source)
    Path(request["output"]).unlink()
    request["reference"] = "ref.wav"
    with pytest.raises(ValueError, match="文字稿"):
        worker.build_command(request, source)


@pytest.mark.parametrize("cuda_available", [False, True])
def test_breeze_worker_runs_native_entry_and_emits_metadata(
    worker, tmp_path, monkeypatch, cuda_available
):
    import json
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace

    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(
            cuda=SimpleNamespace(
                is_available=lambda: cuda_available,
                reset_peak_memory_stats=lambda: None,
                max_memory_allocated=lambda: 42 * 1024**2,
                max_memory_reserved=lambda: 64 * 1024**2,
            ),
            inference_mode=nullcontext,
        ),
    )
    source = tmp_path / "third_party/audio-breeze"
    source.mkdir(parents=True)
    (source / "infer.py").write_text(
        "import sys,wave\n"
        "path=sys.argv[sys.argv.index('--output')+1]\n"
        "with wave.open(path,'wb') as out:\n"
        " out.setnchannels(1);out.setsampwidth(2);out.setframerate(24000)\n"
        " out.writeframes(b'\\x10\\x00'*24000)\n"
    )
    model = tmp_path / "models/audio/breeze2"
    model.mkdir(parents=True)
    request = {
        "model_root": str(model),
        "output": str(tmp_path / "out.wav"),
        "metadata_output": str(tmp_path / "metadata.json"),
        "text": "hello",
        "instruct": "calm",
        "seed": 42,
    }
    worker.run(request)
    metadata = json.loads(Path(request["metadata_output"]).read_text())
    assert metadata["duration"] == 1
    assert metadata["sample_rate"] == 24000
    assert metadata["mode"] == "voice_design"
    assert metadata["execution"] == "eager"
    assert metadata["peak_allocated_mib"] == (42 if cuda_available else None)
    assert metadata["peak_reserved_mib"] == (64 if cuda_available else None)
