"""短片归一、静音输入和成片验收的真实媒体边界。"""

import hashlib
import json
import subprocess

import pytest

from minimax.head_swap_media import HeadSwapMedia
from minimax.media_probe import MediaProbe


def make_video(path, *, duration=2, audio=False, fps=30, size="160x90"):
    args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}"]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    args += ["-t", str(duration), "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac"]
    subprocess.run([*args, str(path)], check=True, capture_output=True, timeout=15)
    return path


@pytest.mark.parametrize("audio", [False, True])
def test_prepare_keeps_source_pads_sampling_and_preserves_optional_audio(tmp_path, audio):
    source = make_video(tmp_path / "source.mp4", audio=audio)
    before = hashlib.sha256(source.read_bytes()).digest()
    output = tmp_path / "prepared.mp4"
    info = HeadSwapMedia.prepare(source, output)
    assert (info.width, info.height) == (160, 96)
    assert info.frame_count == 48
    assert info.sample_frames == 56
    assert info.duration == 2
    assert info.has_audio is audio
    assert hashlib.sha256(source.read_bytes()).digest() == before
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)]
        )
    )["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert video["r_frame_rate"] == "24/1"
    assert int(video["nb_frames"]) == 56
    assert any(s["codec_type"] == "audio" for s in streams) is audio


@pytest.mark.parametrize("duration", [1.5, 8.5])
def test_inspect_rejects_short_or_long_input(tmp_path, duration):
    source = make_video(tmp_path / "source.mp4", duration=duration)
    with pytest.raises(ValueError, match="2.*8"):
        HeadSwapMedia.inspect(source)


def test_bad_input_and_existing_destination_are_preserved(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not-a-video")
    with pytest.raises(ValueError):
        HeadSwapMedia.inspect(bad)
    valid = make_video(tmp_path / "valid.mp4")
    output = tmp_path / "existing.mp4"
    output.write_bytes(b"keep-me")
    with pytest.raises((FileExistsError, ValueError)):
        HeadSwapMedia.prepare(valid, output)
    assert output.read_bytes() == b"keep-me"


def test_head_swap_output_accepts_silent_but_checks_expected_audio_and_frames(tmp_path):
    path = make_video(tmp_path / "out.mp4", fps=24)
    assert MediaProbe.head_swap(path, 48, False) == (160, 90, 2.0)
    with pytest.raises(ValueError):
        MediaProbe.head_swap(path, 56, False)
    with pytest.raises(ValueError):
        MediaProbe.head_swap(path, 48, True)
    with pytest.raises(ValueError):
        MediaProbe.video(path)  # 原图生视频仍要求原生音轨。


def test_prepare_failure_removes_partial_only(tmp_path, monkeypatch):
    source = make_video(tmp_path / "source.mp4")
    original = subprocess.run

    def fail(args, **kwargs):
        if args[0] == "ffmpeg":
            raise subprocess.TimeoutExpired(args, 60)
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ValueError):
        HeadSwapMedia.prepare(source, tmp_path / "partial.mp4")
    assert not (tmp_path / "partial.mp4").exists()
    assert source.exists()


@pytest.mark.parametrize("rotation,expected", [(90, (96, 160)), (270, (96, 160)), (180, (160, 96))])
def test_phone_rotation_uses_display_dimensions(tmp_path, rotation, expected):
    source = make_video(tmp_path / "source.mp4", fps=24)
    rotated = tmp_path / "phone.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-display_rotation",
            str(rotation),
            "-i",
            str(source),
            "-c",
            "copy",
            str(rotated),
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    inspected = HeadSwapMedia.inspect(rotated)
    assert (inspected.width, inspected.height) == (
        (90, 160) if rotation in (90, 270) else (160, 90)
    )
    prepared = HeadSwapMedia.prepare(rotated, tmp_path / "prepared.mp4")
    assert (prepared.width, prepared.height) == expected
    decoded = HeadSwapMedia.inspect(tmp_path / "prepared.mp4")
    assert (decoded.width, decoded.height) == expected


@pytest.mark.parametrize(
    "sar,rotation,content_size",
    [("2/1", 0, (320, 96)), ("1/2", 0, (80, 96)), ("2/1", 90, (96, 320)), ("1/2", 90, (96, 80))],
)
def test_non_square_pixels_preserve_display_shape_and_content(
    tmp_path, sar, rotation, content_size
):
    source = tmp_path / "anamorphic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=160x96:r=24",
            "-t",
            "2",
            "-vf",
            f"setsar={sar}",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            str(source),
        ],
        capture_output=True,
        check=True,
        timeout=10,
    )
    if rotation:
        rotated = tmp_path / "rotated.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-display_rotation",
                str(rotation),
                "-i",
                str(source),
                "-c",
                "copy",
                str(rotated),
            ],
            capture_output=True,
            check=True,
            timeout=10,
        )
        source = rotated
    inspected = HeadSwapMedia.inspect(source)
    assert (inspected.width, inspected.height) == content_size
    path = tmp_path / "prepared.mp4"
    info = HeadSwapMedia.prepare(source, path)
    pixels = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        timeout=10,
    )
    lit = [(i % info.width, i // info.width) for i, value in enumerate(pixels) if value > 128]
    assert lit
    assert (
        max(x for x, y in lit) - min(x for x, y in lit) + 1,
        max(y for x, y in lit) - min(y for x, y in lit) + 1,
    ) == content_size
