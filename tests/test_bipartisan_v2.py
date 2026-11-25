import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def module():
    spec = importlib.util.spec_from_file_location(
        "v2_edit", ROOT / "productions/bipartisan-v2/edit.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_v2_timeline_is_contiguous_and_preserves_news_and_silence():
    scenes = module().build_plan()
    assert scenes[0]["start"] == 0
    assert scenes[-1]["end"] == 65
    for a, b in zip(scenes, scenes[1:], strict=False):
        assert a["end"] == b["start"]
    by_key = {x["key"]: x for x in scenes}
    assert (by_key["NEWS_A"]["start"], by_key["NEWS_A"]["end"]) == (39, 47)
    assert (by_key["NEWS_B"]["start"], by_key["split"]["end"]) == (47, 55)
    assert (by_key["PM"]["start"], by_key["PM"]["end"]) == (55, 63)
    assert (by_key["end"]["start"], by_key["end"]["end"]) == (63, 65)


def test_v2_map_coordinates_cover_canada_identically():
    spec = json.loads((ROOT / "productions/bipartisan-v2/project.json").read_text())
    assert [(x["lon"], x["lat"]) for x in spec["map"]["markers"]] == [(-85, 51)]
    assert spec["map"]["identical_coordinates"] is True


def test_music_is_exactly_zero_from_canada_through_end():
    mod = module()
    assert mod.music_gain(54.999) > 0
    assert mod.music_gain(55) == 0
    assert mod.music_gain(64.999) == 0
    assert mod.music_gain(-1) == 0


def test_completed_state_requires_a_real_nonempty_file(tmp_path):
    mod = module()
    with pytest.raises(ValueError, match="missing"):
        mod.asset(tmp_path, {"video_X": {"status": "completed", "local": "missing.mp4"}}, "video_X")


def test_edit_entry_renders_small_fixture_with_real_ffmpeg(tmp_path):
    """用本地色块与音频跑通导出、字幕、海报和清单的实际装配。"""
    import subprocess
    import wave

    mod = module()
    assets = tmp_path / "assets"
    assets.mkdir()
    fixture = assets / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=64x36:r=24:d=8",
            "-c:v",
            "libx264",
            str(fixture),
        ],
        check=True,
        capture_output=True,
    )
    with wave.open(str(assets / "fixture.wav"), "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 48000 * 34)
    countries = ["United States of America", "Canada", "Greenland", "Mexico"]
    (assets / "countries.geojson").write_text(
        json.dumps(
            {
                "features": [
                    {
                        "properties": {"ADMIN": country},
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[-100, 40], [-80, 40], [-90, 55], [-100, 40]]],
                        },
                    }
                    for country in countries
                ]
            }
        )
    )
    recording = {"file": "assets/fixture.wav", "source_start": 0}
    spec = {
        "shots": [],
        "map": {"markers": []},
        "export_size": [64, 36],
        "music": {"recordings": {"political": recording, "news": recording}},
    }
    (tmp_path / "project.json").write_text(json.dumps(spec))
    state = {}
    for scene in mod.build_plan():
        if scene["kind"] in ["talk", "news", "broll"]:
            prefix = "broll_" if scene["kind"] == "broll" else "video_"
            state[prefix + scene["key"]] = {"status": "completed", "local": "assets/fixture.mp4"}
    (tmp_path / "run.json").write_text(json.dumps(state))
    (tmp_path / "sources.json").write_text('{"fixture":true}')
    result = mod.edit(tmp_path)
    output = tmp_path / "output"
    probe = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(output / "v2-final.mp4"),
            ],
            check=True,
            capture_output=True,
        ).stdout
    )
    video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
    assert (video["width"], video["height"]) == (64, 36)
    assert video["r_frame_rate"] == "24/1"
    assert float(probe["format"]["duration"]) == pytest.approx(65, abs=0.05)
    assert result["audio_qa"]["music_peak_after_55"] == 0
    assert result["audio_qa"]["mix_peak_after_63"] == 0
    assert (output / "preview.mp4").read_bytes() == (output / "v2-preview.mp4").read_bytes()
    assert json.loads((output / "sources.json").read_text()) == {"fixture": True}
    assert (output / "poster.jpg").stat().st_size > 0


def test_timing_keeps_full_slot_with_long_leading_silence(tmp_path):
    import wave

    import numpy as np

    path = ROOT / "productions/bipartisan-v2/make.py"
    spec = importlib.util.spec_from_file_location("v2_make", path)
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    assets = tmp_path / "assets"
    assets.mkdir()
    signal = (np.sin(np.arange(36000) * 2 * np.pi * 220 / 24000) * 10000).astype("<i2")
    with wave.open(str(assets / "voice.wav"), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(signal.tobytes())
    client = make.Production.__new__(make.Production)
    client.directory = tmp_path
    client.state = {"audio_PM": {"local": "assets/voice.wav"}}
    client.spec = {
        "shots": [{"id": "PM", "character": "canada", "start": 55, "end": 63, "leading": 2.4}]
    }
    client.save = lambda: None

    def upload(key, path):
        client.state[key] = {"local": str(path.relative_to(tmp_path)), "file": {"id": "fixture"}}

    client.upload_file = upload
    client.make("timing")
    assert make.duration(assets / "padded_PM.wav") == pytest.approx(8, abs=1 / 24000)
    with wave.open(str(assets / "padded_PM.wav"), "rb") as source:
        audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    assert np.max(np.abs(audio[: round(2.4 * 24000)])) == 0
    assert np.max(np.abs(audio[round(2.4 * 24000) : 4 * 24000])) > 5000


def test_timing_rejects_cache_after_silence_or_source_changes(tmp_path):
    import wave

    import numpy as np

    spec = importlib.util.spec_from_file_location(
        "v2_make", ROOT / "productions/bipartisan-v2/make.py"
    )
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    assets = tmp_path / "assets"
    assets.mkdir()
    signal = (np.sin(np.arange(36000) * 2 * np.pi * 220 / 24000) * 10000).astype("<i2")
    with wave.open(str(assets / "voice.wav"), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(signal.tobytes())
    client = make.Production.__new__(make.Production)
    client.directory = tmp_path
    client.state = {"audio_PM": {"id": "source-v1", "local": "assets/voice.wav"}}
    client.spec = {"shots": [{"id": "PM", "start": 55, "end": 63, "leading": 2.4}]}
    client.save = lambda: None

    def upload(key, path):
        client.state[key] = {"local": str(path.relative_to(tmp_path)), "file": {"id": "fixture"}}

    client.upload_file = upload
    client.make("timing")
    client.make("timing")  # unchanged input is reusable
    client.spec["shots"][0]["leading"] = 0.4
    with pytest.raises(ValueError, match="参数已变更"):
        client.make("timing")
    client.spec["shots"][0]["leading"] = 2.4
    client.state["audio_PM"]["id"] = "source-v2"
    with pytest.raises(ValueError, match="参数已变更"):
        client.make("timing")


def test_edit_rejects_a_simultaneous_writer_before_reading_inputs(tmp_path):
    import fcntl

    mod = module()
    with (tmp_path / "run.lock").open("a") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            mod.edit(tmp_path)


def test_upload_rejects_changed_reference_path_or_bytes(tmp_path):
    import hashlib

    spec = importlib.util.spec_from_file_location(
        "v2_make", ROOT / "productions/bipartisan-v2/make.py"
    )
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    source = tmp_path / "male.wav"
    source.write_bytes(b"first reference")
    client = make.Production.__new__(make.Production)
    client.directory = tmp_path
    client.state = {
        "ref": {
            "local": "male.wav",
            "file": {"id": "old-reference"},
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        }
    }
    assert client.upload_file("ref", source) == "old-reference"
    alternative = tmp_path / "native-canadian.wav"
    alternative.write_bytes(b"second reference")
    with pytest.raises(ValueError, match="参考素材已变更"):
        client.upload_file("ref", alternative)
    source.write_bytes(b"changed in place")
    with pytest.raises(ValueError, match="参考素材已变更"):
        client.upload_file("ref", source)


def test_loudness_normalization_fills_exact_slot_samples(tmp_path):
    import wave

    import numpy as np

    source = tmp_path / "voice.wav"
    signal = (np.sin(np.arange(83648) * 2 * np.pi * 220 / 24000) * 1000).astype("<i2")
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(signal.tobytes())
    mod = module()
    assert mod.pcm(source, 3.5).shape == (168000, 2)
    normalized = mod.pcm(source, 3.5, normalize=True, loudness=-16)
    assert normalized.shape == (168000, 2)
    assert np.max(np.abs(normalized)) > 0.05


def test_legacy_image_cache_accepts_server_normalization(tmp_path):
    import io

    from PIL import Image

    spec = importlib.util.spec_from_file_location(
        "v2_make", ROOT / "productions/bipartisan-v2/make.py"
    )
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    source = tmp_path / "portrait.png"
    Image.new("RGB", (1672, 941), "navy").save(source)
    image = Image.open(source).convert("RGB")
    image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    normalized = io.BytesIO()
    image.save(normalized, format="PNG")

    class HTTP:
        def open(self, url, timeout):
            return io.BytesIO(normalized.getvalue())

    client = make.Production.__new__(make.Production)
    client.directory = tmp_path
    client.state = {"image": {"local": "portrait.png", "file": {"id": "existing-upload"}}}
    client.http = HTTP()
    client.api = "http://fixture"
    client.save = lambda: None
    assert client.upload_file("image", source) == "existing-upload"
    assert "sha256" in client.state["image"]


def test_video_driver_and_trim_keep_the_original_speech_slot(tmp_path):
    import shutil
    import subprocess
    import wave

    spec = importlib.util.spec_from_file_location(
        "v2_make", ROOT / "productions/bipartisan-v2/make.py"
    )
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    assets = tmp_path / "assets"
    assets.mkdir()
    fixture = tmp_path / "raw.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x36:r=24:d=1.125",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x36:r=24:d=2.875",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v",
            "libx264",
            str(fixture),
        ],
        check=True,
        capture_output=True,
    )
    padded = assets / "padded_T3.wav"
    with wave.open(str(padded), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 43200)
    client = make.Production.__new__(make.Production)
    client.directory = tmp_path
    client.spec = {
        "lip_sync_model": "h3",
        "characters": {"president": {"seed": 1}},
        "shots": [
            {
                "id": "T3",
                "character": "president",
                "start": 20.8,
                "end": 22.6,
                "video_audio": "assets/driver.wav",
                "video_trim_start": 1.125,
            }
        ],
    }
    client.state = {
        "padded_T3": {"file": {"id": "original-speech"}, "local": "assets/padded_T3.wav"}
    }
    client.save = lambda: None
    client.upload_file = lambda key, path: key

    def job(key, payload):
        shutil.copy2(fixture, assets / "video_T3.mp4")
        client.state[key] = {"request": payload, "local": "assets/video_T3.mp4"}

    client.job = job
    client.make("video")
    result = client.state["video_T3"]
    assert result["request"]["reference_id"] == "driver_T3"
    assert result["raw_local"] == "assets/video_T3.mp4"
    assert make.duration(tmp_path / result["local"]) == pytest.approx(1.8, abs=1 / 24)
    rgb = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(tmp_path / result["local"]),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )
    assert rgb[2] > rgb[0]  # trim removes the red pre-roll; the speech shot starts blue
