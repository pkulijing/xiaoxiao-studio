"""视频裁剪入口的时间线、归属和失败清理。"""

import io
import math

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.video_clip import VideoClip
from tests.test_mobile_service import setup as setup
from tests.test_segmented_head_swap_media import metadata, video


@pytest.mark.parametrize("audio", [False, True])
def test_real_clip_preserves_audio_and_requested_frames(setup, tmp_path, audio):
    _, _, service = setup
    source = video(tmp_path / "source.mp4", 3, audio=audio)
    with service.origins.using("development"):
        result = VideoClip(service).create(
            0.5, 1.25, stream=source.open("rb"), filename="source.mp4"
        )
    streams = metadata(service.file_path(result["id"]))
    assert int(next(s for s in streams if s["codec_type"] == "video")["nb_frames"]) == 18
    assert any(s["codec_type"] == "audio" for s in streams) is audio
    assert result["duration"] == 0.75
    assert result["origin"] == "development"
    assert len(service.unused_uploads(origin="development")) == 1
    assert len(list(service.roots["input"].iterdir())) == 1


@pytest.mark.parametrize(
    "start,end", [(-1, 1), (1, 1), (2, 1), (0, 0.01), (0, 4), (math.nan, 1), (0, math.inf)]
)
def test_invalid_range_cleans_all_temporary_files(setup, tmp_path, start, end):
    _, _, service = setup
    source = video(tmp_path / "source.mp4", 2)
    with source.open("rb") as stream, pytest.raises(ValueError):
        VideoClip(service).create(start, end, stream=stream, filename="source.mp4")
    assert service.unused_uploads() == []
    assert list(service.roots["input"].iterdir()) == []


def test_existing_source_stays_unchanged_and_only_clip_registered(setup, tmp_path):
    _, _, service = setup
    source = video(tmp_path / "source.mp4", 3)
    original = service.segmented_head_swap.upload(source.open("rb"), "source.mp4")
    before = service.file_path(original["id"]).read_bytes()
    result = VideoClip(service).create(1, 2, source_id=original["id"])
    assert result["id"] != original["id"]
    assert service.file_path(original["id"]).read_bytes() == before
    assert service._public_file(service._file(original["id"])) == original
    assert len(service.unused_uploads()) == 2


def test_source_size_bound_and_decode_failure_leave_no_asset(setup, monkeypatch):
    from minimax.audio_source_routes import SourceTooLargeError

    _, _, service = setup
    monkeypatch.setattr(VideoClip, "MAX_BYTES", 3)
    with pytest.raises(SourceTooLargeError):
        VideoClip(service).create(0, 1, stream=io.BytesIO(b"1234"), filename="source.mp4")
    with pytest.raises(ValueError):
        VideoClip(service).create(0, 1, stream=io.BytesIO(b"bad"), filename="source.mp4")
    assert service.unused_uploads() == []
    assert list(service.roots["input"].iterdir()) == []


def test_endpoint_auth_parameters_and_missing_source(setup):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.post("/api/video/clip", data={"start": 0, "end": 1}).status_code == 401
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        assert client.post("/api/video/clip", data={"start": 0, "end": 1}).status_code == 403
        headers = {"X-CSRF-Token": csrf}
        assert (
            client.post("/api/video/clip", data={"start": 0, "end": 1}, headers=headers).status_code
            == 400
        )
        assert (
            client.post(
                "/api/video/clip",
                data={"start": 0, "end": 1, "source_id": "missing"},
                headers=headers,
            ).status_code
            == 404
        )
        assert client.post("/api/video/clip", data={"end": 1}, headers=headers).status_code == 422


def test_short_clip_is_padded_for_model_and_assembled_to_one_frame(tmp_path):
    from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia
    from tests.test_segmented_head_swap_media import trim

    source = video(tmp_path / "source.mp4", 1 / 24)
    info = SegmentedHeadSwapMedia.inspect(source)
    segment = SegmentedHeadSwapMedia.plan(info)[0]
    prepared = tmp_path / "prepared.mp4"
    result = SegmentedHeadSwapMedia.prepare(source, prepared, segment)
    assert result.sample_frames >= 48
    assert result.frame_count == 1
    trimmed = trim(prepared, tmp_path / "trimmed.mp4", 1)
    final = tmp_path / "final.mp4"
    SegmentedHeadSwapMedia.assemble([trimmed], source, final, 1, False)
    assert int(next(s for s in metadata(final) if s["codec_type"] == "video")["nb_frames"]) == 1


def test_endpoint_stream_upload_and_existing_source_origin(setup, tmp_path):
    config, fake, _ = setup
    source = video(tmp_path / "source.mp4", 3, audio=True)
    with TestClient(create_app(config, fake, poll=False)) as client:
        service = client.app.state.service
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}
        with source.open("rb") as stream:
            response = client.post(
                "/api/video/clip",
                data={"start": 0.5, "end": 1.5},
                files={"file": ("source.mp4", stream)},
                headers=headers,
            )
        assert response.status_code == 200, response.text
        original = response.json()
        assert original["origin"] == "development"
        response = client.post(
            "/api/video/clip",
            data={"start": 0, "end": 0.5, "source_id": original["id"]},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["duration"] == 0.5
        assert len(service.unused_uploads(origin="development")) == 2
        assert len(list(service.roots["input"].iterdir())) == 2
        response = client.post(
            "/api/video/clip",
            data={"start": 0, "end": 1, "source_id": original["id"]},
            files={"file": ("source.mp4", b"bad")},
            headers=headers,
        )
        assert response.status_code == 400
        response = client.post(
            "/api/video/clip",
            data={"start": "nan", "end": 1, "source_id": original["id"]},
            headers=headers,
        )
        assert response.status_code == 400


def test_endpoint_receive_limit_preserves_assets_and_source_file_closed(setup, monkeypatch):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        service = client.app.state.service
        monkeypatch.setattr(service.segmented_head_swap, "MAX_BYTES", 1)
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        response = client.post(
            "/api/video/clip",
            data={"start": 0, "end": 1},
            files={"file": ("source.mp4", b"x" * 70000)},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 413
        assert service.unused_uploads() == []
        assert list(service.roots["input"].iterdir()) == []


def test_ffmpeg_failure_does_not_persist_source_or_output(setup, tmp_path, monkeypatch):
    import subprocess

    _, _, service = setup
    source = video(tmp_path / "source.mp4", 2)
    original = subprocess.run

    def fail(args, **kwargs):
        if args[0] == "ffmpeg":
            raise subprocess.TimeoutExpired(args, 120)
        return original(args, **kwargs)

    monkeypatch.setattr("minimax.video_clip.subprocess.run", fail)
    with source.open("rb") as stream, pytest.raises(ValueError, match="截取失败"):
        VideoClip(service).create(0, 1, stream=stream, filename="source.mp4")
    assert service.unused_uploads() == []
    assert list(service.roots["input"].iterdir()) == []


def test_rotated_non_square_pixels_preserve_display_dimensions(setup, tmp_path):
    from tests.test_segmented_head_swap_media import run

    _, _, service = setup
    encoded = video(tmp_path / "encoded.mp4", 2, sar="3/2")
    source = tmp_path / "rotated.mp4"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-display_rotation",
        "90",
        "-i",
        str(encoded),
        "-c",
        "copy",
        str(source),
    )
    with source.open("rb") as stream:
        clip = VideoClip(service).create(0, 1, stream=stream, filename="source.mp4")
    assert (clip["width"], clip["height"]) == (96, 240)
    v = next(s for s in metadata(service.file_path(clip["id"])) if s["codec_type"] == "video")
    assert (int(v["width"]), int(v["height"])) == (96, 240)
    assert v["sample_aspect_ratio"] == "1:1"
    assert not any(d.get("rotation") for d in v.get("side_data_list", []))


def test_clip_preserves_delayed_audio_alignment(setup, tmp_path):
    import array

    from tests.test_segmented_head_swap_media import run

    _, _, service = setup
    source = video(tmp_path / "source.mp4", 3, audio=True, offset=1)
    with source.open("rb") as stream:
        clip = VideoClip(service).create(0.5, 2, stream=stream, filename="source.mp4")
    samples = array.array(
        "h",
        run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(service.file_path(clip["id"])),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "pipe:1",
        ),
    )
    assert max(abs(v) for v in samples[:3000]) < 100
    assert max(abs(v) for v in samples[5000:]) > 1000


def test_colliding_output_is_never_removed(setup, tmp_path, monkeypatch):
    _, _, service = setup
    source = video(tmp_path / "source.mp4", 2)
    occupied = service._path({"kind": "input", "path": "occupied.mp4"})
    occupied.write_bytes(b"existing-user-content")
    monkeypatch.setattr("minimax.video_clip.uuid4", lambda: "occupied")
    with source.open("rb") as stream, pytest.raises(FileExistsError):
        VideoClip(service).create(0, 1, stream=stream, filename="source.mp4")
    assert occupied.read_bytes() == b"existing-user-content"
