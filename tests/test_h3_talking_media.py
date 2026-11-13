import subprocess
import wave

import pytest
from PIL import Image

from minimax.h3_talking_media import H3TalkingMedia


@pytest.mark.parametrize(
    "source,expected",
    [
        ((1920, 1080), (1024, 576)),
        ((1080, 1920), (576, 1024)),
        ((512, 512), (512, 512)),
        ((1001, 703), (820, 576)),
    ],
)
def test_geometry_keeps_source_aspect_and_32_grid(source, expected):
    geometry = H3TalkingMedia.geometry(*source)
    assert geometry.output_size == expected
    assert all(v % 32 == 0 for v in geometry.canvas_size)
    assert all(0 <= c - o < 32 for c, o in zip(geometry.canvas_size, expected, strict=True))
    picture = Image.new("RGB", source, "red")
    assert geometry.prepare(picture).crop(geometry.crop_box).getpixel((0, 0)) == (255, 0, 0)


def test_finalize_checks_raw_then_crops_only_padding_and_preserves_audio(tmp_path):
    # 独立真值：820x576 内容，832x576 模型画布，左侧对齐补边 6px。
    geometry = H3TalkingMedia.geometry(1001, 703)
    raw, audio, result = [tmp_path / p for p in ("raw.mp4", "voice.wav", "result.mp4")]
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 6240)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=832x576:r=24:d=0.92",
            "-i",
            str(audio),
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(raw),
        ],
        check=True,
    )
    H3TalkingMedia.finish(raw, audio, result, geometry, 0.39)
    info = H3TalkingMedia.probe(result)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (820, 576)
    assert abs(float(video["duration"]) - 0.39) <= 1 / 24
    with pytest.raises(FileExistsError):
        H3TalkingMedia.finish(raw, audio, result, geometry, 0.39)


def test_finalize_rejects_wrong_raw_canvas(tmp_path):
    raw, audio, output = [tmp_path / p for p in ("raw.mp4", "voice.wav", "out.mp4")]
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=64x64:r=24:d=1",
            "-c:v",
            "libx264",
            str(raw),
        ],
        check=True,
    )
    with pytest.raises(ValueError, match="尺寸|画布"):
        H3TalkingMedia.finish(raw, audio, output, H3TalkingMedia.geometry(512, 512), 0.5)
    assert not output.exists()


def test_finalize_twenty_seconds_preserves_full_duration(tmp_path):
    raw, audio, output = [tmp_path / p for p in ("raw.mp4", "voice.wav", "out.mp4")]
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 320000)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=512x512:r=24",
            "-frames:v",
            "481",
            "-c:v",
            "libx264",
            str(raw),
        ],
        check=True,
    )
    H3TalkingMedia.finish(raw, audio, output, H3TalkingMedia.geometry(512, 512), 20)
    info = H3TalkingMedia.probe(output)
    for stream in info["streams"]:
        assert abs(float(stream["duration"]) - 20) <= 1 / 24


def test_finalize_rejects_over_twenty_seconds_before_reading_media(tmp_path):
    with pytest.raises(ValueError, match="20"):
        H3TalkingMedia.finish(
            tmp_path / "raw.mp4",
            tmp_path / "voice.wav",
            tmp_path / "out.mp4",
            H3TalkingMedia.geometry(512, 512),
            20.01,
        )
