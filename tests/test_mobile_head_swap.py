"""视频换头输入归属、恢复和最终产物的服务契约。"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.fixture
def media(monkeypatch):
    from minimax.head_swap_media import HeadSwapMedia, VideoInfo

    info = VideoInfo(64, 32, 2.0, False, 48, 56)
    monkeypatch.setattr(HeadSwapMedia, "inspect", lambda path, **kwargs: info)

    def prepare(source, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"prepared")
        return info

    monkeypatch.setattr(HeadSwapMedia, "prepare", prepare)
    return SimpleNamespace(info=info, prepare=prepare)


def inputs(service):
    video = service.upload(b"original-video", "input.MP4")
    image = service.upload(image_bytes(), "head.png")
    return video, image


def submit(service, video, image, **kwargs):
    return service.submit(
        job_payload(
            workflow="video_head_swap", target_id=video["id"], reference_id=image["id"], **kwargs
        )
    )


def test_upload_video_original_and_reuse_are_identity_preserving(setup, media):
    _, _, service = setup
    video, image = inputs(service)
    assert video["duration"] == 2
    assert video["media_type"] == "video/mp4"
    path = service.file_path(video["id"])
    assert path.read_bytes() == b"original-video"
    count = service.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    assert service.reuse(video["id"], media_type="video") == video
    assert service.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == count
    with pytest.raises(ValueError):
        service.reuse(video["id"])
    with pytest.raises(ValueError):
        service.reuse(image["id"], media_type="video")


def test_corrupt_video_upload_leaves_no_file_or_asset(setup, monkeypatch, media):
    from minimax.head_swap_media import HeadSwapMedia

    config, _, service = setup

    def invalid(path, **kwargs):
        raise ValueError("视频损坏")

    monkeypatch.setattr(HeadSwapMedia, "inspect", invalid)
    with pytest.raises(ValueError, match="损坏"):
        service.upload(b"bad", "a.mp4")
    assert service.unused_uploads() == []
    assert list((config.comfy_dir / "input/minimax-mobile").iterdir()) == []


@pytest.mark.parametrize(
    "fault",
    ["missing-reference", "wrong-target", "wrong-reference", "deleted", "missing"],
)
def test_reject_wrong_or_unavailable_input_without_submission(setup, media, fault):
    _, fake, service = setup
    video, image = inputs(service)
    args = {"target_id": video["id"], "reference_id": image["id"]}
    if fault == "missing-reference":
        args.pop("reference_id")
    elif fault == "wrong-target":
        args["target_id"] = image["id"]
    elif fault == "wrong-reference":
        args["reference_id"] = video["id"]
    elif fault == "deleted":
        service._delete_file(video["id"])
    else:
        service.file_path(video["id"]).unlink()
    with pytest.raises((ValueError, KeyError)):
        service.submit(job_payload(workflow="video_head_swap", **args))
    assert fake.sent == []


def test_prepared_file_owned_by_job_and_refs_survive_restart(setup, media):
    config, fake, service = setup
    video, image = inputs(service)
    job = submit(service, video, image)
    prepared = config.comfy_dir / "input" / job["prepared_video"]
    assert prepared.read_bytes() == b"prepared"
    assert {item["id"] for item in job["inputs"]} == {video["id"], image["id"]}
    assert len(service.assets_page()["assets"]) == 2
    assert job["video_frames"] == 48
    assert job["video_has_audio"] is False
    assert any(
        node["class_type"] == "LoadVideo" and node["inputs"]["file"] == job["prepared_video"]
        for node in fake.sent[-1]["prompt"].values()
    )
    payload = job_payload(
        workflow="video_head_swap", target_id=video["id"], reference_id=image["id"]
    )
    payload["id"] = job["id"]
    assert service.submit(payload)["id"] == job["id"]
    assert len(fake.sent) == 1
    restored = MobileService(config, fake)
    try:
        assert restored.get_job(job["id"])["prepared_video"] == job["prepared_video"]
        with pytest.raises(ValueError):
            restored.delete_upload(video["id"])
        with pytest.raises(ValueError):
            restored.delete_job_files(job["id"])
    finally:
        restored.close()


def test_prepare_failure_is_tracked_and_cleans_partial_file(setup, media, monkeypatch):
    from minimax.head_swap_media import HeadSwapMedia

    config, fake, service = setup
    video, image = inputs(service)

    def broken(source, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"partial")
        raise ValueError("归一化失败")

    monkeypatch.setattr(HeadSwapMedia, "prepare", broken)
    job = submit(service, video, image)
    assert not fake.sent
    assert service.list_jobs()[0]["id"] == job["id"]
    assert job["status"] == "failed"
    assert "归一化" in job["error"]
    assert job["id"] not in service.sending
    assert not (config.comfy_dir / "input" / job["prepared_video"]).exists()


def test_only_final_savevideo_output_collected_and_prepared_reclaimed(setup, media, monkeypatch):
    from minimax.media_probe import MediaProbe

    config, fake, service = setup
    video, image = inputs(service)
    job = submit(service, video, image)
    prepared = config.comfy_dir / "input" / job["prepared_video"]
    folder = config.comfy_dir / "output/minimax-mobile" / job["id"]
    folder.mkdir(parents=True)
    (folder / "result_00001_.mp4").write_bytes(b"result")
    seen = []
    monkeypatch.setattr(
        MediaProbe,
        "head_swap",
        lambda path, expected_frames, expected_audio: (
            seen.append((expected_frames, expected_audio)) or (64, 32, 2.0)
        ),
    )
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "33": {
                "images": [
                    {"type": "input", "subfolder": "minimax-mobile", "filename": video["name"]}
                ]
            },
            "92": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.mp4",
                    }
                ]
            },
        },
    }
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "completed", done
    assert len(done["outputs"]) == 1
    assert seen == [(48, False), (48, False)]
    assert not prepared.exists()
    assert service.file_path(video["id"]).exists()
    assert (
        service.reuse(done["outputs"][0]["id"], media_type="video")["id"]
        == done["outputs"][0]["id"]
    )
    assert service.delete_job_files(job["id"])["deleted"]


def test_video_upload_and_typed_reuse_api(setup, media):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        reply = client.post(
            "/api/files", files={"file": ("clip.mp4", b"original-video")}, headers=headers
        )
        assert reply.status_code == 200, reply.text
        url = f"/api/files/{reply.json()['id']}/reuse"
        assert client.post(url, headers=headers).status_code == 409
        assert client.post(url + "?media_type=video", headers=headers).json() == reply.json()
        assert client.post(url + "?media_type=audio", headers=headers).status_code == 409


def test_unknown_submission_preserves_prepared_until_queue_absence_is_confirmed(
    setup, media, monkeypatch
):
    config, fake, service = setup
    video, image = inputs(service)
    original = fake.request

    def uncertain(method, path, payload=None):
        if path == "/prompt":
            raise ValueError("response missing")
        return original(method, path, payload)

    monkeypatch.setattr(fake, "request", uncertain)
    job = submit(service, video, image)
    prepared = config.comfy_dir / "input" / job["prepared_video"]
    assert job["status"] == "unknown"
    service.refresh()
    assert prepared.exists()
    result = service.delete_jobs([job["id"]])["results"][0]
    assert result["pending"]
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert not prepared.exists()


def test_prepared_cleanup_denied_is_recorded_and_retryable(setup, media, monkeypatch):
    config, fake, service = setup
    video, image = inputs(service)
    job = submit(service, video, image)
    prepared = config.comfy_dir / "input" / job["prepared_video"]
    fake.records[job["id"]] = {"status": {"status_str": "error"}, "outputs": {}}
    unlink = Path.unlink

    def denied(path, *args, **kwargs):
        if path == prepared:
            raise PermissionError("denied")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", denied)
        service.refresh()
        failed = service.get_job(job["id"])
        assert failed["status"] == "failed"
        assert failed["prepared_cleanup_error"] == "denied"
        assert prepared.exists()
    restored = MobileService(config, fake)
    try:
        restored.refresh()
        assert not prepared.exists()
        assert restored.get_job(job["id"])["prepared_reclaimed"]
    finally:
        restored.close()


def test_rejected_comfy_submission_immediately_reclaims_prepared(setup, media, monkeypatch):
    from minimax.mobile_service import MobileRejected

    config, fake, service = setup
    video, image = inputs(service)

    original = fake.request

    def reject(method, path, payload=None):
        if path == "/prompt":
            raise MobileRejected("invalid node")
        return original(method, path, payload)

    monkeypatch.setattr(fake, "request", reject)
    job = submit(service, video, image)
    assert job["status"] == "failed"
    assert job["id"] not in service.sending
    assert not (config.comfy_dir / "input" / job["prepared_video"]).exists()


def test_uploaded_video_asset_can_be_deleted_but_active_reference_protects_it(setup, media):
    _, _, service = setup
    unused = service.upload(b"unused", "unused.mp4")
    assert service.delete_assets([unused["id"]])["results"][0]["deleted"]
    video, image = inputs(service)
    submit(service, video, image)
    assert not service.delete_assets([video["id"]])["results"][0]["deleted"]
    assert service.file_path(video["id"]).exists()


def test_generated_source_and_reference_use_original_paths_and_block_parent_deletion(setup, media):
    from tests.test_mobile_reuse import output_image

    config, fake, service = setup
    # 不依赖另一条生成工作流的解码器，给原任务登记一条视频资产。
    parent = service.submit(job_payload())
    parent.update(status="completed")
    service._save(parent)
    folder = config.comfy_dir / "output/minimax-mobile" / parent["id"]
    folder.mkdir(parents=True)
    (folder / "source.mp4").write_bytes(b"source")
    video = service._register("output", f"{parent['id']}/source.mp4", 64, 32, "video/mp4", 2)
    service.db.execute("INSERT INTO refs VALUES(?,?,?)", (parent["id"], video["id"], "outputs"))
    service.db.commit()
    reference = output_image(config, fake, service)
    job = submit(service, video, reference)
    loads = [n["inputs"]["image"] for n in job["graph"].values() if n["class_type"] == "LoadImage"]
    assert loads == [f"minimax-mobile/{service._file(reference['id'])['path']} [output]"]
    assert not service.delete_job_files(parent["id"])["deleted"]
    assert service.file_path(video["id"]).exists()


def test_prepare_does_not_block_reads_and_refresh_preserves_local_submission(
    setup, media, monkeypatch
):
    import threading

    from minimax.head_swap_media import HeadSwapMedia

    config, fake, service = setup
    video, image = inputs(service)
    token, _ = service.new_session()
    entered, release, read_done = (threading.Event() for _ in range(3))
    payload = job_payload(
        workflow="video_head_swap", target_id=video["id"], reference_id=image["id"]
    )
    results, errors = [], []

    def blocked(source, destination):
        media.prepare(source, destination)
        entered.set()
        assert release.wait(3)
        return media.info

    def send():
        try:
            results.append(service.submit(payload))
        except Exception as exc:
            errors.append(exc)

    def read():
        try:
            assert service.session(token)
            assert service.get_job(payload["id"])["status"] == "submitting"
            assert service.submit(payload)["status"] == "submitting"
            assert service.delete_jobs([payload["id"]])["results"][0]["pending"]
            service.refresh()
            job = service.get_job(payload["id"])
            assert job["status"] == "submitting"
            assert (config.comfy_dir / "input" / job["prepared_video"]).exists()
            read_done.set()
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(HeadSwapMedia, "prepare", blocked)
    worker = threading.Thread(target=send)
    worker.start()
    assert entered.wait(1)
    reader = threading.Thread(target=read)
    reader.start()
    try:
        assert read_done.wait(1), "视频预处理持有服务锁，阻塞会话或任务读取"
    finally:
        release.set()
        worker.join(3)
        reader.join(3)
    assert not errors
    assert len(fake.sent) == 1
    assert results[0]["status"] == "queued"
    assert results[0]["hidden"]
    assert results[0]["delete_outputs_pending"]
    assert payload["id"] not in service.sending


def test_blank_description_submits_current_reference_without_caption(setup, media):
    _, fake, service = setup
    video, image = inputs(service)
    job = submit(service, video, image, prompt="")
    assert job["status"] == "queued"
    graph = fake.sent[-1]["prompt"]
    assert graph["104"]["inputs"]["ref_images.ref_image_0"] == ["30", 0]
    assert not any(n["class_type"] == "TextGenerate" for n in graph.values())
    assert graph["30"]["inputs"]["image"].endswith(service.file_path(image["id"]).name)
