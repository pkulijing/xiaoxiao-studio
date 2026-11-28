"""分段换头的视频边界与真实 ffmpeg 时间线验证。"""

import hashlib
import json
import subprocess

import pytest

from minimax.head_swap_media import VideoInfo
from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia


def run(*args):
    return subprocess.run(args, capture_output=True, check=True, timeout=30).stdout


def video(path, seconds=2, *, audio=False, offset=0, sar="1/1"):
    args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24"]
    if audio:
        args += [
            "-itsoffset",
            str(offset),
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
        ]
    run(
        *args,
        "-t",
        str(seconds),
        "-vf",
        f"setsar={sar}",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-c:a",
        "aac",
        str(path),
    )
    return path


def metadata(path):
    return json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)))[
        "streams"
    ]


def trim(path, output, frames):
    run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-frames:v",
        str(frames),
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        str(output),
    )
    return output


@pytest.mark.parametrize(
    "frames,expected",
    [
        (1, [1]),
        (47, [47]),
        (48, [48]),
        (192, [192]),
        (193, [120, 73]),
        (241, [120, 121]),
        (287, [120, 167]),
        (288, [120, 120, 48]),
        (7200, [120] * 60),
        (7320, [120] * 61),
    ],
)
def test_plan_covers_every_frame_once(frames, expected):
    info = VideoInfo(160, 96, frames / 24, False, frames, frames)
    plan = SegmentedHeadSwapMedia.plan(info)
    assert [s["frames"] for s in plan] == expected
    assert [s["index"] for s in plan] == list(range(len(expected)))
    assert [
        i for s in plan for i in range(s["start_frame"], s["start_frame"] + s["frames"])
    ] == list(range(frames))
    assert all(s["seconds"] == s["frames"] / 24 for s in plan)


@pytest.mark.parametrize(
    "seconds,valid", [(1 / 24, True), (1.95, True), (2, True), (300, True), (300.05, True)]
)
def test_inspect_exact_duration_bounds(tmp_path, seconds, valid):
    source = video(tmp_path / "source.mp4", seconds)
    if valid:
        info = SegmentedHeadSwapMedia.inspect(source)
        assert info.frame_count == round(seconds * 24)
        if seconds == 300:
            tail = SegmentedHeadSwapMedia.plan(info)[-1]
            prepared = SegmentedHeadSwapMedia.prepare(source, tmp_path / "last.mp4", tail)
            assert prepared.frame_count == 120
            assert prepared.sample_frames == 124
    else:
        with pytest.raises(ValueError):
            SegmentedHeadSwapMedia.inspect(source)


@pytest.mark.parametrize("audio", [False, True])
def test_prepare_assemble_full_timeline_and_audio(tmp_path, audio):
    source = video(tmp_path / "source.mp4", 10.5, audio=audio)
    before = hashlib.sha256(source.read_bytes()).digest()
    info = SegmentedHeadSwapMedia.inspect(source)
    plan = SegmentedHeadSwapMedia.plan(info)
    paths = []
    prepared_paths = []
    for segment in plan:
        path = tmp_path / f"prepared-{segment['index']}.mp4"
        prepared = SegmentedHeadSwapMedia.prepare(source, path, segment)
        assert prepared.frame_count == segment["frames"]
        assert prepared.sample_frames % 17 == 5
        assert prepared.sample_frames >= prepared.frame_count
        assert not prepared.has_audio
        streams = metadata(path)
        assert len(streams) == 1
        assert int(streams[0]["nb_frames"]) == prepared.sample_frames
        assert streams[0]["r_frame_rate"] == "24/1"
        prepared_paths.append(path)
        paths.append(trim(path, tmp_path / f"result-{segment['index']}.mp4", segment["frames"]))
    output = tmp_path / "final.mp4"
    SegmentedHeadSwapMedia.assemble(paths, source, output, info.frame_count, audio)
    streams = metadata(output)
    assert int(next(s for s in streams if s["codec_type"] == "video")["nb_frames"]) == 252
    assert any(s["codec_type"] == "audio" for s in streams) is audio
    assert hashlib.sha256(source.read_bytes()).digest() == before
    # 同一时间线相邻片段无重复帧：比较真实解码后的低分辨率灰阶内容。
    expected = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(source),
        "-vf",
        "scale=16:10",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    actual = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(output),
        "-vf",
        "scale=16:10",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    assert len(actual) == len(expected)
    assert sum(abs(a - b) for a, b in zip(actual, expected, strict=True)) / len(actual) < 3
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [source.name, output.name, *(p.name for p in paths), *(p.name for p in prepared_paths)]
    )


def test_assemble_preserves_delayed_audio_silence(tmp_path):
    import array

    source = video(tmp_path / "source.mp4", audio=True, offset=0.5)
    path = trim(source, tmp_path / "segment.mp4", 48)
    output = tmp_path / "final.mp4"
    SegmentedHeadSwapMedia.assemble([path], source, output, 48, True)
    samples = array.array(
        "h",
        run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(output),
            "-map",
            "0:a:0",
            "-ar",
            "8000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ),
    )
    assert max(abs(s) for s in samples[:3000]) < 100
    assert max(abs(s) for s in samples[5000:8000]) > 1000
    assert 16000 <= len(samples) <= 16200


@pytest.mark.parametrize("sar,rotation,expected", [("2/1", 0, (320, 96)), ("1/2", 90, (96, 96))])
def test_prepare_respects_rotation_and_sample_aspect_ratio(tmp_path, sar, rotation, expected):
    source = video(tmp_path / "source.mp4", sar=sar)
    if rotation:
        rotated = tmp_path / "rotated.mp4"
        run(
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
        )
        source = rotated
    info = SegmentedHeadSwapMedia.prepare(
        source, tmp_path / "segment.mp4", {"start_frame": 0, "frames": 48}
    )
    assert (info.width, info.height) == expected
    assert metadata(tmp_path / "segment.mp4")[0]["sample_aspect_ratio"] == "1:1"


def test_outputs_and_sources_are_never_overwritten(tmp_path):
    source = video(tmp_path / "source.mp4")
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(b"keep")
    for destination in (source, existing):
        before = destination.read_bytes()
        with pytest.raises(FileExistsError):
            SegmentedHeadSwapMedia.prepare(source, destination, {"start_frame": 0, "frames": 48})
        with pytest.raises(FileExistsError):
            SegmentedHeadSwapMedia.assemble([source], source, destination, 48, False)
        assert destination.read_bytes() == before


def test_failures_cleanup_only_owned_temporary_files(tmp_path, monkeypatch):
    source = video(tmp_path / "source.mp4")
    sentinel = tmp_path / "unrelated.part.mp4"
    sentinel.write_bytes(b"keep")
    original = subprocess.run

    def fail(args, **kwargs):
        if args[0] == "ffmpeg":
            assert kwargs["timeout"] <= 120
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ValueError):
        SegmentedHeadSwapMedia.prepare(
            source, tmp_path / "prepared.mp4", {"start_frame": 0, "frames": 48}
        )
    with pytest.raises(ValueError):
        SegmentedHeadSwapMedia.assemble([source], source, tmp_path / "final.mp4", 48, False)
    assert {p.name for p in tmp_path.iterdir()} == {source.name, sentinel.name}


@pytest.mark.parametrize(
    "segment",
    [
        {"start_frame": -1, "frames": 48},
        {"start_frame": 0, "frames": 0},
        {"start_frame": 30, "frames": 48},
        {"start_frame": 0, "frames": 193},
    ],
)
def test_prepare_rejects_invalid_segment(tmp_path, segment):
    source = video(tmp_path / "source.mp4")
    with pytest.raises(ValueError):
        SegmentedHeadSwapMedia.prepare(source, tmp_path / "prepared.mp4", segment)
    assert not (tmp_path / "prepared.mp4").exists()


def test_non_24fps_source_uses_one_global_frame_timeline(tmp_path):
    source = tmp_path / "source.mp4"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "nullsrc=s=64x64:r=30,geq=lum='mod(N*17,220)+16':cb=128:cr=128",
        "-t",
        "10.5",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        str(source),
    )
    info = SegmentedHeadSwapMedia.inspect(source)
    paths = []
    for segment in SegmentedHeadSwapMedia.plan(info):
        prepared = tmp_path / f"prepared-{segment['index']}.mp4"
        SegmentedHeadSwapMedia.prepare(source, prepared, segment)
        paths.append(
            trim(prepared, tmp_path / f"trimmed-{segment['index']}.mp4", segment["frames"])
        )
    output = tmp_path / "full.mp4"
    SegmentedHeadSwapMedia.assemble(paths, source, output, info.frame_count, False)
    expected = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(source),
        "-vf",
        "fps=24,scale=1:1",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    actual = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(output),
        "-vf",
        "scale=1:1",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    assert len(actual) == len(expected) == 252
    assert max(abs(a - b) for a, b in zip(actual, expected, strict=True)) <= 3


def test_publish_race_does_not_overwrite_new_destination(tmp_path, monkeypatch):
    source = video(tmp_path / "source.mp4")
    output = tmp_path / "final.mp4"
    original = SegmentedHeadSwapMedia._run

    def create_competing_output(args):
        original(args)
        output.write_bytes(b"concurrent-output")

    monkeypatch.setattr(SegmentedHeadSwapMedia, "_run", create_competing_output)
    with pytest.raises(FileExistsError):
        SegmentedHeadSwapMedia.assemble([source], source, output, 48, False)
    assert output.read_bytes() == b"concurrent-output"
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}


def test_missing_audio_fails_without_publishing(tmp_path):
    source = video(tmp_path / "source.mp4")
    output = tmp_path / "final.mp4"
    with pytest.raises(ValueError):
        SegmentedHeadSwapMedia.assemble([source], source, output, 48, True)
    assert not output.exists()
