"""验证本片实际合成入口与续跑保护，不调用 GPU 或网络。"""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

PRODUCTION = Path(__file__).resolve().parents[1] / "productions/bipartisan"


def load(name):
    spec = importlib.util.spec_from_file_location(name, PRODUCTION / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_changed_parameters_cannot_silently_reuse_old_job(tmp_path):
    cls = load("produce").Production
    production = cls.__new__(cls)
    production.state = {"image": {"id": "old-id", "status": "completed", "request": {"seed": 1}}}
    with pytest.raises(ValueError, match="参数已变更"):
        production.job("image", {"seed": 2})
    assert production.state["image"]["id"] == "old-id"


def test_real_composition_entry_preserves_audio_timeline_and_subtitles(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    clip = assets / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x180:r=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(clip),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    (tmp_path / "project.json").write_text(
        json.dumps(
            {
                "title": "fixture",
                "output": {"fps": 24},
                "shots": [
                    {
                        "id": "A",
                        "character": "adviser",
                        "dialogue": "Hello.",
                        "subtitle_zh": "你好。",
                        "hold_after": 0.2,
                    }
                ],
            }
        )
    )
    (tmp_path / "run.json").write_text(
        json.dumps(
            {
                "padded_A": {"parameters": {"hold_after": 0.2}},
                "video_A": {
                    "id": "fixture-job",
                    "status": "completed",
                    "local": "assets/fixture.mp4",
                },
            }
        )
    )
    module = load("assemble")
    manifest = module.assemble(tmp_path)
    assert manifest["duration"] == 1.0
    assert manifest["synthetic_voices"] is True
    assert manifest["shots"][0]["start"] == 0
    assert manifest["shots"][0]["end"] == 1
    srt = (tmp_path / "output/subtitles.srt").read_text()
    assert "00:00:00,180 --> 00:00:00,800" in srt
    assert "你好。" in srt
    for name in ("preview.mp4", "master.mp4"):
        data = module.probe(tmp_path / "output" / name)
        video = next(s for s in data["streams"] if s["codec_type"] == "video")
        audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
        assert (video["width"], video["height"], video["r_frame_rate"]) == (1024, 576, "24/1")
        assert audio["sample_rate"] == "48000"
        assert abs(float(data["format"]["duration"]) - 1) < 0.05


def test_changed_pause_cannot_reuse_old_timing(tmp_path):
    cls = load("produce").Production
    production = cls.__new__(cls)
    production.directory = tmp_path
    production.spec = {"shots": [{"id": "A", "character": "adviser", "hold_after": 4}]}
    production.state = {
        "audio_A": {"result": {"outputs": [{"id": "source"}]}},
        "padded_A": {
            "file": {"id": "old-padded"},
            "parameters": {
                "source_id": "source",
                "hold_after": 2,
                "speed": 0.9,
                "leading_silence": 0.18,
            },
        },
    }
    with pytest.raises(ValueError, match="停顿参数已变更"):
        production.prepare_timing()
