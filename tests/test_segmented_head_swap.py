"""长视频换头从主入口提交、恢复、停止与归属契约。"""

import io
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from minimax.head_swap_media import VideoInfo
from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.fixture
def segmented(setup, monkeypatch):
    config, fake, service = setup
    info = VideoInfo(64, 32, 12.125, True, 291, 294)
    # 长片既有资产可从资产库直接选用，不复制原件。
    source = service._path({"kind": "input", "path": "long.mp4"})
    source.write_bytes(b"long-source")
    video = service._register("input", "long.mp4", 64, 32, "video/mp4", info.duration)
    picture = service.upload(image_bytes(), "head.png")
    monkeypatch.setattr("minimax.head_swap_media.HeadSwapMedia.inspect", lambda *a, **kw: info)
    payload = job_payload(
        workflow="video_head_swap", target_id=video["id"], reference_id=picture["id"], prompt=""
    )
    return SimpleNamespace(config=config, fake=fake, service=service, info=info, payload=payload)


def mock_media(monkeypatch):
    def prepare(source, destination, segment):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"prepared")
        frames = segment["frames"]
        return VideoInfo(64, 32, frames / 24, False, frames, frames + (5 - frames % 17) % 17)

    def assemble(paths, source, output, frames, has_audio):
        assert all(path.exists() for path in paths)
        assert source.read_bytes() == b"long-source"
        output.write_bytes(b"final")

    monkeypatch.setattr("minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.prepare", prepare)
    monkeypatch.setattr(
        "minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.assemble", assemble
    )
    monkeypatch.setattr(
        "minimax.media_probe.MediaProbe.head_swap",
        lambda path, expected_frames, expected_audio: (64, 32, expected_frames / 24),
    )


def complete_segment(env, job):
    segment = job["segments"][job["current_index"]]
    name = f"result_s{segment['index']}_a{segment['attempt']}_00001_.mp4"
    folder = env.config.comfy_dir / "output/minimax-mobile" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"segment")
    env.fake.queue = {"queue_running": [], "queue_pending": []}
    env.fake.records[segment["backend_id"]] = {
        "status": {"completed": True},
        "outputs": {
            "92": {
                "images": [
                    {"type": "output", "subfolder": f"minimax-mobile/{job['id']}", "filename": name}
                ]
            }
        },
    }
    env.service.refresh()
    return env.service.get_job(job["id"])


def test_long_swap_main_entry_stages_and_assembles_with_origin(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    with env.service.origins.using("development"):
        job = env.service.submit(env.payload)
    assert job["status"] == "queued"
    assert [(s["start_frame"], s["frames"]) for s in job["segments"]] == [
        (0, 120),
        (120, 120),
        (240, 51),
    ]
    assert env.fake.sent[0]["prompt_id"] == job["segments"][0]["backend_id"]
    assert env.fake.sent[0]["prompt"]["trim_frames"]["inputs"]["length"] == 120
    assert "audio" not in env.fake.sent[0]["prompt"]["91"]["inputs"]
    assert env.service.submit(env.payload)["id"] == job["id"]
    assert len(env.fake.sent) == 1
    for _ in range(3):
        job = complete_segment(env, job)
    assert job["status"] == "completed", job
    assert len(env.fake.sent) == 3
    assert job["seconds"] == 291 / 24
    assert len(job["outputs"]) == 4
    assert job["final_id"] in {o["id"] for o in job["outputs"]}
    assert all(o["origin"] == "development" for o in job["outputs"])
    assert env.service.file_path(env.payload["target_id"]).read_bytes() == b"long-source"


def test_unknown_swap_never_resends_and_recovers_original_backend_id(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    original = env.fake.request

    def uncertain(method, path, payload=None):
        result = original(method, path, payload)
        if path == "/prompt":
            raise httpx.ReadTimeout("response lost")
        return result

    monkeypatch.setattr(env.fake, "request", uncertain)
    job = env.service.submit(env.payload)
    assert job["status"] == "unknown"
    with pytest.raises(ValueError):
        env.service.segmented_head_swap.action(job["id"], "resume")
    env.service.refresh()
    assert len(env.fake.sent) == 1
    restored = MobileService(env.config, env.fake)
    try:
        restored.refresh()
        current = restored.get_job(job["id"])
        assert current["segments"][0]["backend_id"] == job["segments"][0]["backend_id"]
        assert current["status"] == "queued"
        assert len(env.fake.sent) == 1
    finally:
        restored.close()


def test_stop_preserves_first_segment_and_resume_sends_only_next(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    job = env.service.submit(env.payload)
    env.service.segmented_head_swap.action(job["id"], "stop")
    job = complete_segment(env, job)
    assert job["status"] == "failed"
    assert job["segments"][0]["status"] == "completed"
    assert len(env.fake.sent) == 1
    job = env.service.segmented_head_swap.action(job["id"], "resume")
    assert job["current_index"] == 1
    assert len(env.fake.sent) == 2
    assert job["revision"] == 1


def test_merge_failure_retry_does_not_regenerate_segments(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    job = env.service.submit(env.payload)
    for _ in range(2):
        job = complete_segment(env, job)
    with monkeypatch.context() as patch:
        patch.setattr(
            "minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.assemble",
            lambda *a, **kw: (_ for _ in ()).throw(ValueError("merge failed")),
        )
        job = complete_segment(env, job)
    assert job["status"] == "failed"
    assert all(s["status"] == "completed" for s in job["segments"])
    job = env.service.segmented_head_swap.action(job["id"], "resume")
    assert job["status"] == "completed"
    assert len(env.fake.sent) == 3


def test_long_swap_reserves_gpu_between_segments(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    job = env.service.submit(env.payload)
    env.fake.queue = {"queue_running": [], "queue_pending": []}
    waiting = env.service.submit(job_payload())
    assert waiting["status"] == "waiting"
    assert waiting["queue_position"] == 1
    assert len(env.fake.sent) == 1
    assert env.service.get_job(job["id"])["status"] == "queued"


def test_prepare_does_not_block_reads_stop_or_delete(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    entered, release = threading.Event(), threading.Event()
    from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia

    prepare = SegmentedHeadSwapMedia.prepare
    errors = []

    def blocked(*args):
        entered.set()
        assert release.wait(5)
        return prepare(*args)

    monkeypatch.setattr(SegmentedHeadSwapMedia, "prepare", blocked)

    def submit():
        try:
            env.service.submit(env.payload)
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=submit)
    worker.start()
    try:
        assert entered.wait(2)
        job = env.service.get_job(env.payload["id"])
        assert job["status"] == "submitting"
        env.service.segmented_head_swap.action(job["id"], "stop")
        assert env.service.delete_jobs([job["id"]])["results"][0]["pending"]
        env.service.refresh()
    finally:
        release.set()
        worker.join(6)
    assert not errors
    assert len(env.fake.sent) == 0  # 删除发生在发送前，不再启动生成。


def test_long_source_upload_is_bounded_and_development_owned(setup, monkeypatch):
    _, _, service = setup
    monkeypatch.setattr(
        "minimax.head_swap_media.HeadSwapMedia.inspect",
        lambda *a, **kw: VideoInfo(64, 32, 12, False, 288, 294),
    )

    class Bounded(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 1024 * 1024
            return super().read(size)

    with service.origins.using("development"):
        result = service.segmented_head_swap.upload(Bounded(b"source"), "long.mp4")
    assert result["duration"] == 12
    assert result["origin"] == "development"
    assert service.list_jobs() == []
    with pytest.raises(ValueError):
        service.segmented_head_swap.upload(Bounded(b"source"), "not.mp3")


def test_long_source_route_auth_csrf_and_action(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    with TestClient(create_app(env.config, env.fake, poll=False)) as client:
        assert (
            client.post(
                "/api/video-head-swaps/source", files={"file": ("long.mp4", b"source")}
            ).status_code
            == 401
        )
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}
        assert (
            client.post(
                "/api/video-head-swaps/source", files={"file": ("long.mp4", b"source")}
            ).status_code
            == 403
        )
        result = client.post(
            "/api/video-head-swaps/source", files={"file": ("long.mp4", b"source")}, headers=headers
        )
        assert result.status_code == 200, result.text
        assert result.json()["origin"] == "development"
        job = client.post("/api/jobs", json=env.payload, headers=headers)
        assert job.status_code == 200, job.text
        result = client.post(
            f"/api/video-head-swaps/{job.json()['id']}/action",
            json={"action": "stop"},
            headers=headers,
        )
        assert result.status_code == 200, result.text
        assert result.json()["stop_requested"]


def test_completed_but_invalid_output_fails_and_can_retry_current_segment(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    job = env.service.submit(env.payload)
    backend = job["segments"][0]["backend_id"]
    env.fake.queue = {"queue_running": [], "queue_pending": []}
    env.fake.records[backend] = {
        "status": {"completed": True},
        "outputs": {
            "92": {
                "images": [
                    {"type": "output", "subfolder": "foreign", "filename": "result_s0_a0_bad.mp4"}
                ]
            }
        },
    }
    env.service.refresh()
    failed = env.service.get_job(job["id"])
    assert failed["status"] == "failed"
    assert len(env.fake.sent) == 1
    resumed = env.service.segmented_head_swap.action(job["id"], "resume")
    assert resumed["segments"][0]["attempt"] == 1
    assert resumed["segments"][0]["backend_id"] != backend
    assert len(env.fake.sent) == 2


def test_fraction_just_above_eight_seconds_uses_new_source_range(segmented, monkeypatch):
    mock_media(monkeypatch)
    env = segmented
    monkeypatch.setattr(
        "minimax.head_swap_media.HeadSwapMedia.inspect",
        lambda *a, **kw: VideoInfo(64, 32, 8.01, False, 192, 192),
    )
    job = env.service.submit(env.payload)
    assert len(job["segments"]) == 1
    assert job["segments"][0]["frames"] == 192


def test_oversized_source_is_removed_without_registration(segmented, monkeypatch):
    from minimax.audio_source_routes import SourceTooLargeError
    from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia

    env = segmented
    before = {p.name for p in env.service.roots["input"].iterdir()}
    monkeypatch.setattr(SegmentedHeadSwapMedia, "MAX_BYTES", 8)
    with pytest.raises(SourceTooLargeError):
        env.service.segmented_head_swap.upload(io.BytesIO(b"too large"), "long.mp4")
    assert {p.name for p in env.service.roots["input"].iterdir()} == before


def test_long_source_receive_limit_and_origin_validation(segmented, monkeypatch):
    env = segmented
    with TestClient(create_app(env.config, env.fake, poll=False)) as client:
        service = client.app.state.service
        monkeypatch.setattr(service.segmented_head_swap, "MAX_BYTES", 1)
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        before = service.unused_uploads()
        data = (
            b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="long.mp4"\r\nContent-Type: video/mp4\r\n\r\n'
            + b"x" * 70000
            + b"\r\n--boundary--\r\n"
        )
        response = client.post(
            "/api/video-head-swaps/source",
            content=iter([data[:35000], data[35000:]]),
            headers={**headers, "Content-Type": "multipart/form-data; boundary=boundary"},
        )
        assert response.status_code == 413
        assert service.unused_uploads() == before
        response = client.post(
            "/api/video-head-swaps/source",
            files={"file": ("long.mp4", b"source")},
            headers={**headers, "X-MiniMax-Origin": "invalid"},
        )
        assert response.status_code == 422


def test_single_frame_source_uses_padded_model_and_returns_one_frame(segmented, monkeypatch):
    env = segmented
    mock_media(monkeypatch)
    monkeypatch.setattr(
        "minimax.head_swap_media.HeadSwapMedia.inspect",
        lambda *a, **kw: VideoInfo(64, 32, 1 / 24, False, 1, 56),
    )

    def prepare(source, destination, segment):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"prepared")
        return VideoInfo(64, 32, 1 / 24, False, 1, 56)

    monkeypatch.setattr("minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.prepare", prepare)
    job = env.service.submit(env.payload)
    assert job["status"] == "queued", job
    assert job["video_frames"] == 1
    graph = env.fake.sent[0]["prompt"]
    assert graph["104"]["inputs"]["length"] == 56
    assert graph["trim_frames"]["inputs"]["length"] == 1
    job = complete_segment(env, job)
    assert job["status"] == "completed", job
    assert job["seconds"] == 1 / 24
