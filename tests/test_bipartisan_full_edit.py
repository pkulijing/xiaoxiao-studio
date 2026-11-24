"""完整初版按明确源时长编排，不截断对白；音轨采样率显式控制。"""

import importlib.util
import json
import struct
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IDS = ["S02", "S03", "S04", "S05a", "S05b", "S06a", "S06b", "S06c", "S07a", "S07b", "S09"]


def editor():
    spec = importlib.util.spec_from_file_location(
        "full_edit", ROOT / "productions/bipartisan-full/edit.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plan_inputs():
    spec = {"target_seconds": 90, "shots": [{"id": key, "hold_after": 1} for key in IDS]}
    state = {}
    for key in IDS:
        state["video_" + key] = {"status": "completed", "local": key + ".mp4"}
        state["padded_" + key] = {"parameters": {"hold_after": 1}}
    return spec, state


def test_90_second_plan_uses_remainder_for_news_without_truncating_dialogue(tmp_path, monkeypatch):
    module = editor()
    spec, state = plan_inputs()
    monkeypatch.setattr(module, "seconds", lambda _: 5.0)
    scenes = module.build_plan(tmp_path, spec, state)
    assert sum(s["frames"] for s in scenes) == 2160
    assert scenes[-1]["end"] == 90
    assert next(s for s in scenes if s["key"] == "news")["duration"] == 8
    assert all(s["duration"] == 5 for s in scenes if s["kind"] == "talk")
    assert len(scenes) == 20
    spec["target_seconds"] = 50
    with pytest.raises(ValueError, match="不截断台词"):
        module.build_plan(tmp_path, spec, state)


def test_edited_pause_cannot_reuse_a_stale_full_film_clip(tmp_path, monkeypatch):
    module = editor()
    spec, state = plan_inputs()
    monkeypatch.setattr(module, "seconds", lambda _: 5.0)
    spec["shots"][0]["hold_after"] = 3
    with pytest.raises(ValueError, match="停顿与已生成音轨不符"):
        module.build_plan(tmp_path, spec, state)


@pytest.mark.parametrize("sample_rate", [16000, 24000, 44100, 48000])
def test_pcm_counts_after_resampling_and_pads_silence(tmp_path, sample_rate):
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        stream.writeframes(struct.pack("<h", 1000) * (sample_rate // 2))
    pcm = editor().pcm(source, 48000)
    assert len(pcm) == 48000 * 4
    assert any(pcm[: 12000 * 4])
    assert pcm[-12000 * 4 :] == bytes(12000 * 4)


def test_full_edit_entrypoint_with_real_media_fixture(tmp_path):
    module = editor()
    spec, state = plan_inputs()
    spec.update(title="Fixture", image_model="moss", export_size=[320, 180], voice_sources={})
    for shot in spec["shots"]:
        shot["subtitle_zh"] = "测试对白"
    spec["shots"].append({"id": "S01", "hold_after": 0.1, "subtitle_zh": "测试旁白"})
    assets = tmp_path / "assets"
    assets.mkdir()
    video = assets / "source.mp4"
    module.command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=gray:s=160x90:r=24:d=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )
    audio = assets / "source.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(16000))
    for key in IDS:
        state["video_" + key]["local"] = "assets/source.mp4"
        state["padded_" + key]["local"] = "assets/source.wav"
    state["padded_S01"] = {"local": "assets/source.wav"}
    for key in ("capitol", "datacenter", "protest", "meeting", "signing"):
        state["broll_" + key] = {"status": "completed", "local": "assets/source.mp4"}
    state["score"] = {"status": "completed", "local": "assets/source.wav", "id": "fixture-score"}
    from PIL import Image

    for key in ("veto", "rejected", "news", "end"):
        Image.new("RGB", (160, 90), "black").save(assets / f"graphic_{key}.png")
    (assets / "map_source.json").write_text("{}")
    (tmp_path / "project.json").write_text(json.dumps(spec))
    (tmp_path / "run.json").write_text(json.dumps(state))
    manifest = module.edit(tmp_path)
    assert manifest["duration"] == 90
    assert manifest["width"] == 320
    for name in ("preview.mp4", "master.mp4"):
        output = tmp_path / "output" / name
        probe = module.core.probe(output)
        assert float(probe["format"]["duration"]) == pytest.approx(90, abs=0.05)
        assert {s["codec_type"] for s in probe["streams"]} == {"video", "audio"}
    assert "测试对白" in (tmp_path / "output/subtitles.srt").read_text()
