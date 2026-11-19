"""离线长语音复用口播续接，验证状态继承、音频合并和失败清理。"""

import importlib.util
import json
import sys
import wave
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture(params=[False, True])
def worker(monkeypatch, request):
    path = Path(__file__).resolve().parents[1] / "scripts/audio_breeze_worker.py"
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("audio_breeze_worker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(
            cuda=SimpleNamespace(
                is_available=lambda: request.param,
                reset_peak_memory_stats=lambda: None,
                max_memory_allocated=lambda: 42 * 1024**2,
                max_memory_reserved=lambda: 64 * 1024**2,
            ),
            inference_mode=nullcontext,
        ),
    )
    module.test_cuda_available = request.param
    return module


@dataclass(frozen=True)
class Config:
    max_new_tokens: int = 1500
    max_seq_len: int = 2048


@pytest.fixture
def synthesis(tmp_path):
    request = {
        "model_root": str(tmp_path / "models/audio/breeze2"),
        "output": str(tmp_path / "out.wav"),
        "metadata_output": str(tmp_path / "metadata.json"),
        "text": ("今天一起沿着河岸散步，看看秋天的风景。" * 12 + "。") * 3,
        "instruct": "温柔自然",
        "seed": 107,
        "language": "Chinese",
    }
    prepared, seeds, calls = [], [], []
    engine = SimpleNamespace(
        runtime=SimpleNamespace(config=Config(), sample_rate=24000),
        np=np,
        tokenizer=object(),
        audio_tokenizer=object(),
        model=object(),
        set_seeds=seeds.append,
        select_template=lambda native: "design",
        get_template=lambda name: name,
    )

    def prepare(*args, **kwargs):
        prepared.append((args, kwargs))
        return {"first": True}

    engine.prepare_inputs = prepare

    class Continuation:
        def __init__(self, runtime):
            self.state = None
            self.closed = False
            self.samples = 24000
            self.fail = False

        def stream(self, turn, text, inputs, seed):
            calls.append((turn, text, inputs, seed, self.state))
            if self.fail and len(calls) == 2:
                raise ValueError("native failure")
            if self.state is None:
                self.state = SimpleNamespace(cache_length=0)
            yield SimpleNamespace(audio=np.full(self.samples, 0.1, dtype=np.float32))
            self.state.cache_length += 100

        def close(self):
            self.closed = True

    continuation = Continuation(engine.runtime)
    return request, engine, continuation, prepared, seeds, calls


def invoke(worker, synthesis):
    request, engine, continuation, *_ = synthesis

    def factory(root, request, *, max_seq_len):
        assert request["fast_options"] == {
            "fast_backbone_decode": True,
            "fast_depth_decoder": True,
            "fast_codec": True,
        }
        engine.runtime.config = replace(engine.runtime.config, max_seq_len=max_seq_len)
        return engine

    worker.run(request, engine_factory=factory, continuation_factory=lambda runtime: continuation)


def test_segments_share_one_continuation_and_save_ordered_audio(worker, synthesis):
    request, engine, continuation, prepared, seeds, calls = synthesis
    invoke(worker, synthesis)
    assert continuation.closed
    assert seeds == [107]
    assert len(prepared) == 1
    assert len(calls) > 2
    assert calls[0][2] == {"first": True}
    assert all(call[2] is None for call in calls[1:])
    assert len({id(call[4]) for call in calls[1:]}) == 1
    assert len({call[0] for call in calls}) == 1
    assert "".join(call[1] for call in calls) == request["text"]
    assert all(len(call[1]) <= 220 for call in calls)
    assert engine.runtime.config.max_seq_len >= 8192
    metadata = json.loads(Path(request["metadata_output"]).read_text())
    assert metadata["duration"] == len(calls)
    assert metadata["peak_allocated_mib"] == (42 if worker.test_cuda_available else None)
    assert metadata["peak_reserved_mib"] == (64 if worker.test_cuda_available else None)
    assert [s["cache_after"] for s in metadata["segments"]] == [
        100 * (i + 1) for i in range(len(calls))
    ]
    assert metadata["segments"][1]["cache_before"] == 100
    with wave.open(request["output"]) as stream:
        assert stream.getnframes() == 24000 * len(calls)
        assert stream.getparams()[:3] == (1, 2, 24000)


@pytest.mark.parametrize("problem", ["failure", "duration", "invalid"])
def test_failure_closes_continuation_without_success_metadata(worker, synthesis, problem):
    request, _, continuation, *_ = synthesis
    if problem == "failure":
        continuation.fail = True
    elif problem == "duration":
        continuation.samples = 24000 * 301
    else:
        continuation.samples = 0
    with pytest.raises(ValueError):
        invoke(worker, synthesis)
    assert continuation.closed
    assert not Path(request["metadata_output"]).exists()


def test_clone_template_keeps_reference_and_instruction(worker, synthesis):
    request, engine, _, prepared, *_ = synthesis
    request.update(reference="/reference.wav", reference_text="原始台词")
    native = []
    engine.select_template = lambda request: native.append(request) or "clone"
    invoke(worker, synthesis)
    assert native[0]["ref_audio_path"] == "/reference.wav"
    assert native[0]["ref_text"] == "原始台词"
    assert native[0]["instruction"] == "温柔自然"
    assert prepared[0][1]["guidance_scale"] == 4


def test_existing_outputs_and_invalid_requests_do_not_initialize_model(worker, synthesis):
    request, *_ = synthesis
    Path(request["output"]).write_bytes(b"original")
    with pytest.raises(FileExistsError):
        invoke(worker, synthesis)
    assert Path(request["output"]).read_bytes() == b"original"
    Path(request["output"]).unlink()
    request.update(reference="/reference.wav", reference_text="")
    with pytest.raises(ValueError, match="文字稿"):
        invoke(worker, synthesis)


def test_english_segments_use_word_boundaries_and_longer_character_budget(worker, synthesis):
    request, _, _, _, _, calls = synthesis
    request.update(language="English", text="A slow afternoon by the river. " * 40)
    invoke(worker, synthesis)
    assert all(len(call[1]) <= 440 for call in calls)
    assert any(len(call[1]) > 220 for call in calls)
    assert "".join(call[1] for call in calls).replace(" ", "") == request["text"].replace(" ", "")


def test_segment_budget_adapts_to_measured_speech_rate(worker):
    parts = worker.SpeechSegments("今天一起沿着河岸散步，看看秋天的风景。" * 100, "Chinese")
    first = next(parts)
    assert 90 <= len(first) <= 140
    parts.observe(len(first), 50)
    second = next(parts)
    assert len(second) < len(first)
    parts.observe(len(second), 10)
    third = next(parts)
    assert len(third) > len(second)
