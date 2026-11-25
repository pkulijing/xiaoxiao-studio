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
            self.capacity = 100000
            self.closes = 0

        def has_capacity(self, text):
            return self.state is None or self.state.cache_length < self.capacity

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
            self.closes += 1
            self.state = None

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
        continuation.samples = 24000 * 3601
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


@pytest.mark.parametrize("punctuation", ["，", ",", "；", ";"])
def test_offline_segments_prefer_clause_boundary_over_cutting_mid_clause(worker, punctuation):
    clause = "今天我们沿着河岸一起散步" * 2 + punctuation
    text = clause * 20
    parts = list(worker.SpeechSegments(text, "Chinese"))
    assert "".join(parts) == text
    assert all(part.endswith(punctuation) for part in parts)


def test_offline_segments_prefer_sentence_end_before_comma(worker):
    text = "甲" * 100 + "。" + "乙" * 20 + "，" + "丙" * 100
    assert next(worker.SpeechSegments(text, "Chinese")) == "甲" * 100 + "。"


def test_offline_segments_without_punctuation_are_bounded(worker):
    parts = list(worker.SpeechSegments("甲" * 700, "Chinese"))
    assert "".join(parts) == "甲" * 700
    assert max(map(len, parts)) <= 138


@pytest.mark.parametrize("external_reference", [False, True])
def test_context_rollover_uses_fixed_voice_reference_and_preserves_every_segment(
    worker, synthesis, external_reference
):
    request, engine, continuation, _, seeds, calls = synthesis
    continuation.capacity = 200
    if external_reference:
        request.update(reference="/reference.wav", reference_text="固定参考台词")
    natives, anchor_samples = [], []

    def select(native):
        natives.append(dict(native))
        if native.get("ref_audio_path") and not external_reference:
            with wave.open(native["ref_audio_path"]) as stream:
                anchor_samples.append(stream.readframes(stream.getnframes()))
        return "clone" if "ref_audio_path" in native else "design"

    engine.select_template = select
    invoke(worker, synthesis)
    assert len(natives) >= 2
    assert continuation.closes == len(natives)
    assert len(seeds) == len(natives)
    assert all(seed == request["seed"] for seed in seeds)
    resumed = natives if external_reference else natives[1:]
    assert len({native["ref_audio_path"] for native in resumed}) == 1
    assert all(
        native["ref_text"] == ("固定参考台词" if external_reference else calls[0][1])
        for native in resumed
    )
    assert all(native["instruction"] == "温柔自然" for native in resumed)
    if not external_reference:
        assert anchor_samples and all(samples == anchor_samples[0] for samples in anchor_samples)
        assert len(anchor_samples[0]) == 24000 * 2
        assert not Path(resumed[0]["ref_audio_path"]).exists()
    assert "".join(call[1] for call in calls) == request["text"]
    metadata = json.loads(Path(request["metadata_output"]).read_text())
    assert metadata["sessions"] == len(natives)
    assert [part["session"] for part in metadata["segments"]] == [i // 2 for i in range(len(calls))]
    with wave.open(request["output"]) as stream:
        assert stream.getnframes() == len(calls) * 24000


def test_worker_accepts_more_than_five_minutes(worker, synthesis):
    request, _, continuation, *_ = synthesis
    request["text"] = "这是完整的长语音。"
    continuation.samples = 24000 * 301
    invoke(worker, synthesis)
    assert json.loads(Path(request["metadata_output"]).read_text())["duration"] == 301


def test_sessions_restart_after_two_minutes_even_when_context_still_fits(worker, synthesis):
    request, _, continuation, _, _, calls = synthesis
    continuation.samples = 24000 * 61
    invoke(worker, synthesis)
    metadata = json.loads(Path(request["metadata_output"]).read_text())
    assert metadata["sessions"] > 1
    assert [part["session"] for part in metadata["segments"]] == [i // 2 for i in range(len(calls))]


def test_abnormally_short_output_cannot_expand_chinese_segment_budget(worker):
    parts = worker.SpeechSegments("甲" * 1000, "Chinese")
    parts.observe(120, 5)
    assert len(next(parts)) <= 138
