"""手机入口的文件生命周期与任务恢复契约。"""

import io
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileConfig, MobileService


def image_bytes(size=(32, 24), fmt="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", size, "red").save(stream, format=fmt)
    return stream.getvalue()


class FakeComfy:
    def __init__(self):
        self.sent = []
        self.records = {}
        self.queue = {"queue_running": [], "queue_pending": []}
        self.fail = False
        self.reject = False

    def request(self, method, path, payload=None):
        if self.fail:
            raise httpx.ConnectError("offline")
        if path == "/system_stats":
            return {"system": {}}
        if path == "/prompt":
            if self.reject:
                raise ValueError("节点校验失败")
            self.sent.append(payload)
            self.queue["queue_pending"].append([0, payload["prompt_id"]])
            return {"prompt_id": payload["prompt_id"], "node_errors": {}}
        if path.startswith("/history/"):
            key = path.split("/")[-1]
            return {key: self.records[key]} if key in self.records else {}
        if path == "/queue":
            return self.queue
        if path == "/minimax/gpu":
            return {
                "cached_models": 0,
                "reserved_bytes": 0,
                "allocated_bytes": 0,
                "allocator_backend": "native",
                "release_pending": False,
                "free_bytes": 24 * 1024**3,
                "total_bytes": 24 * 1024**3,
            }
        if path == "/free":
            return {}
        raise AssertionError(path)


@pytest.fixture
def setup(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    config = MobileConfig(
        repo, tmp_path / "comfy", tmp_path / "data", "test-password", allowed_hosts=("testserver",)
    )
    fake = FakeComfy()
    config.clock = lambda: 1700000000
    config.monotonic = lambda: 1000
    service = MobileService(config, fake)
    return config, fake, service


def job_payload(**values):
    return {"id": str(uuid4()), "workflow": "moss", "prompt": "红色小狐狸", **values}


def test_flash_submit_persists_actual_graph_and_options(setup, monkeypatch):
    from minimax.video_models import VIDEO_MODELS

    _, fake, service = setup
    original = fake.request
    info = {
        "HyperFlowLoader": {
            "input": {"required": {"unet_name": [[VIDEO_MODELS["flash_int8"]["filename"]]]}}
        },
        "HyperFlowSigmas": {},
    }
    monkeypatch.setattr(
        fake,
        "request",
        lambda method, path, payload=None: (
            info if path == "/object_info" else original(method, path, payload)
        ),
    )
    target = service.upload(image_bytes((1024, 576)), "portrait.png")
    job = service.submit(
        job_payload(workflow="i2v", target_id=target["id"], video_model="flash_int8", video_steps=8)
    )
    persisted = service.get_job(job["id"])
    assert (
        persisted["video_model"],
        persisted["video_steps"],
        persisted["video_sample_frames"],
    ) == ("flash_int8", 8, 124)
    assert fake.sent[-1]["prompt"]["9"]["class_type"] == "HyperFlowSigmas"
    assert persisted["graph"] == fake.sent[-1]["prompt"]
    monkeypatch.setattr(fake, "request", lambda *args, **kwargs: {})
    assert (
        service.submit(job_payload(id=job["id"], workflow="i2v", video_model="flash_int8"))["id"]
        == job["id"]
    )


def test_unavailable_flash_rejects_before_gpu_preparation(setup, monkeypatch):
    _, fake, service = setup
    monkeypatch.setattr(fake, "request", lambda *args, **kwargs: {})
    monkeypatch.setattr(service, "prepare_gpu_task", lambda *args: pytest.fail("不应触碰GPU"))
    with pytest.raises(ValueError, match="节点尚未加载"):
        target = service.upload(image_bytes(), "source.png")
        service.submit(
            job_payload(workflow="i2v", video_model="flash_int8", target_id=target["id"])
        )


def test_history_snapshot_pagination_and_active_queries(setup, monkeypatch):
    _, _, service = setup
    ids = []
    for _ in range(25):
        job = service.submit(job_payload())
        job["status"] = "completed"
        service._save(job)
        ids.append(job["id"])
    first = service.jobs_page()
    assert first["total"] == 25
    assert [job["id"] for job in first["jobs"]] == list(reversed(ids))[:12]
    active = service.submit(job_payload())
    second = service.jobs_page(page=2, snapshot=first["snapshot"])
    third = service.jobs_page(page=3, snapshot=first["snapshot"])
    assert second["total"] == 25
    assert [job["id"] for job in second["jobs"] + third["jobs"]] == list(reversed(ids))[12:]
    assert service.jobs_page()["total"] == 26
    assert service.jobs_page(page=99)["page"] == 3
    monkeypatch.setattr(service, "list_jobs", lambda: pytest.fail("不应读取全部历史"))
    read_ids = []
    original = service.get_job

    def read(job_id):
        read_ids.append(job_id)
        return original(job_id)

    monkeypatch.setattr(service, "get_job", read)
    assert [job["id"] for job in service.active_jobs()] == [active["id"]]
    service.refresh()
    assert set(read_ids) == {active["id"]}
    assert service.submit(job_payload())["status"] == "queued"


def test_history_workflow_filter_precedes_pagination_and_keeps_snapshot(setup):
    _, _, service = setup
    ids = []
    for index in range(30):
        workflow = "voice_chat" if index % 2 else "tts"
        identifier = f"history-{index}"
        service.db.execute(
            "INSERT INTO jobs(id,body,status,hidden) VALUES (?,?,?,?)",
            (
                identifier,
                json.dumps({"id": identifier, "workflow": workflow, "status": "completed"}),
                "completed",
                index == 1,
            ),
        )
        if workflow == "voice_chat" and index != 1:
            ids.append(identifier)
    service.db.commit()
    first = service.jobs_page(workflow="voice_chat")
    assert first["total"] == 14
    assert [job["id"] for job in first["jobs"]] == ids[::-1][:12]
    # 旧记录仅在 JSON 正文中保存 workflow，筛选无需迁移历史。
    new = service.submit(job_payload())
    new["workflow"] = "voice_chat"
    new["status"] = "completed"
    service._save(new)
    second = service.jobs_page(page=2, snapshot=first["snapshot"], workflow="voice_chat")
    assert second["total"] == 14
    assert [job["id"] for job in second["jobs"]] == ids[::-1][12:]
    assert service.jobs_page(workflow="voice_chat")["total"] == 15
    assert service.jobs_page()["total"] == 30
    assert service.jobs_page(workflow="music")["jobs"] == []
    assert service.jobs_page(page=99, workflow="tts")["page"] == 2
    with pytest.raises(ValueError, match="任务类型"):
        service.jobs_page(workflow="invalid")


def test_legacy_status_migration_is_indexed_and_idempotent(setup):
    config, fake, service = setup
    service.close()
    db = sqlite3.connect(config.data_dir / "mobile.sqlite3")
    db.execute("DROP TABLE jobs")
    db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    db.executemany(
        "INSERT INTO jobs VALUES (?, ?)",
        [
            (status, json.dumps({"id": status, "status": status}))
            for status in ("running", "completed")
        ],
    )
    db.commit()
    db.close()
    for _ in range(2):
        restored = MobileService(config, fake)
        assert [job["id"] for job in restored.active_jobs()] == ["running"]
        plan = restored.db.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM jobs WHERE status='running'"
        ).fetchall()
        assert any("INDEX" in row["detail"] for row in plan)
        restored.close()


def test_assets_cover_referenced_inputs_and_outputs_with_filters(setup):
    config, fake, service = setup
    unused = service.upload(image_bytes(), "unused.png")
    referenced = service.upload(image_bytes(), "reference.png")
    job = service.submit(job_payload(workflow="i2i", target_id=referenced["id"]))
    job = complete(config, fake, service, job)
    output = job["outputs"][0]
    missing = service.upload(image_bytes(), "missing.png")
    service.file_path(missing["id"]).unlink()
    deleted = service.upload(image_bytes(), "delete.png")
    service.delete_upload(deleted["id"])
    video = service._register("output", "video.mp4", 32, 24, "video/mp4", 5)
    (service.roots["output"] / "video.mp4").write_bytes(b"video")
    result = service.assets_page(page_size=2)
    assert result["total"] == 5
    assert len(result["assets"]) == 2
    assets = {item["id"]: item for item in service.assets_page()["assets"]}
    assert assets[unused["id"]]["can_delete"]
    assert assets[referenced["id"]]["job_ids"] == [job["id"]]
    assert assets[referenced["id"]]["can_delete"]
    assert assets[output["id"]]["source"] == "output"
    assert assets[output["id"]]["can_delete"]
    assert not assets[missing["id"]]["available"]
    assert deleted["id"] not in assets
    assert service.assets_page(media_type="image", source="output")["total"] == 1
    assert service.assets_page(media_type="video")["assets"][0]["id"] == video["id"]
    assert service.assets_page(query=unused["name"])["total"] == 1
    assert service.assets_page(query="%")["total"] == 0


def test_paginated_api_validation_and_single_job(setup):
    config, fake, _ = setup
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        client.post("/api/login", json={"password": "test-password"})
        service = app.state.service
        for _ in range(13):
            job = service.submit(job_payload())
            job["status"] = "completed"
            service._save(job)
        response = client.get("/api/jobs").json()
        assert response["total"] == 13 and len(response["jobs"]) == 12
        filtered = client.get("/api/jobs?workflow=moss").json()
        assert filtered["total"] == 13 and len(filtered["jobs"]) == 12
        assert client.get("/api/jobs?workflow=voice_chat").json()["total"] == 0
        assert "graph" not in response["jobs"][0]
        assert client.get("/api/jobs/active").json() == {"jobs": []}
        assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "completed"
        assert client.get("/api/jobs/missing").status_code == 404
        assert client.get("/api/assets").json()["assets"] == []
        for path in (
            "/api/jobs?page=0",
            "/api/jobs?page_size=101",
            "/api/jobs?snapshot=-1",
            "/api/jobs?workflow=invalid",
            "/api/jobs?workflow=",
            "/api/assets?media_type=anything",
            "/api/assets?source=anything",
        ):
            assert client.get(path).status_code == 422, path


def complete(config, fake, service, job):
    folder = config.comfy_dir / "output" / "minimax-mobile" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result_00001_.png").write_bytes(image_bytes())
    fake.records[job["id"]] = {
        "status": {"completed": True, "status_str": "success"},
        "outputs": {
            "save": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.png",
                    }
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    return service.get_job(job["id"])


def test_roundtrip_and_restart(setup):
    config, fake, service = setup
    uploaded = service.upload(image_bytes(), "../../手机照片.png")
    assert uploaded["width"] == 32
    assert ".." not in uploaded["name"]
    payload = job_payload(workflow="qwen", target_id=uploaded["id"], reference_id=uploaded["id"])
    job = service.submit(payload)
    assert service.submit(payload)["id"] == job["id"]
    assert len(fake.sent) == 1
    with pytest.raises(ValueError, match="执行|排队|使用"):
        service.delete_job_files(job["id"])
    job = complete(config, fake, service, job)
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["status"] == "completed"
    result = restored.file_path(job["outputs"][0]["id"])
    assert result.read_bytes() == image_bytes()
    cleaned = restored.delete_job_files(job["id"])
    assert cleaned["deleted"]
    assert not result.exists()
    assert list((config.comfy_dir / "input" / "minimax-mobile").glob("*.png")) == []
    assert restored.delete_job_files(job["id"])["deleted"]


def test_unknown_submission_never_resubmits_or_allows_delete(setup, monkeypatch):
    _, fake, service = setup
    original = fake.request

    def fail_prompt(method, path, payload=None):
        if path == "/prompt":
            raise httpx.ConnectError("offline during submission")
        return original(method, path, payload)

    monkeypatch.setattr(fake, "request", fail_prompt)
    payload = job_payload()
    job = service.submit(payload)
    assert job["status"] == "unknown"
    monkeypatch.setattr(fake, "request", original)
    service.submit(payload)
    assert fake.sent == []
    with pytest.raises(ValueError):
        service.delete_job_files(job["id"])


def test_shared_input_and_reuse_keep_original_identity(setup):
    config, fake, service = setup
    file = service.upload(image_bytes(), "photo.png")
    first = service.submit(
        job_payload(workflow="qwen", target_id=file["id"], reference_id=file["id"])
    )
    second = service.submit(
        job_payload(workflow="qwen", target_id=file["id"], reference_id=file["id"])
    )
    first = complete(config, fake, service, first)
    selected = service.reuse(first["outputs"][0]["id"])
    assert selected["id"] == first["outputs"][0]["id"]
    assert not service.delete_job_files(first["id"])["deleted"]
    # 选择本身不占用文件；原结果可清理，共享的上传图继续受第二个任务保护。
    with pytest.raises(KeyError, match="删除"):
        service.file_path(selected["id"])
    assert service.file_path(file["id"]).exists()
    assert second["id"] != first["id"]


@pytest.mark.parametrize("body", [b"not an image", b"<svg></svg>"])
def test_reject_bad_images(setup, body):
    with pytest.raises(ValueError):
        setup[2].upload(body, "test.png")


def test_pixel_limit_and_heic_message(setup):
    config, _, service = setup
    config.max_pixels = 100
    with pytest.raises(ValueError, match="像素"):
        service.upload(image_bytes(), "huge.png")
    with pytest.raises(ValueError, match="HEIC|JPEG"):
        service.upload(b"bad", "phone.HEIC")


def test_path_and_symlink_guard(setup, tmp_path):
    _, _, service = setup
    item = service.upload(image_bytes(), "a.png")
    path = service.file_path(item["id"])
    outside = tmp_path / "private.png"
    outside.write_bytes(b"private")
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ValueError):
        service.file_path(item["id"])
    with pytest.raises(ValueError):
        service.delete_upload(item["id"])
    assert outside.read_bytes() == b"private"


def test_api_auth_csrf_and_lifecycle(setup):
    config, fake, _ = setup
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        assert client.get("/api/jobs").status_code == 401
        assert client.post("/api/login", json={"password": "bad"}).status_code == 401
        login = client.post("/api/login", json={"password": "test-password"})
        csrf = login.json()["csrf_token"]
        assert client.get("/api/session").json()["authenticated"]
        assert (
            client.post("/api/files", files={"file": ("x.png", image_bytes())}).status_code == 403
        )
        headers = {"X-CSRF-Token": csrf}
        assert (
            client.post(
                "/api/files",
                files={"file": ("x.png", image_bytes())},
                headers={**headers, "Origin": "https://evil.test"},
            ).status_code
            == 403
        )
        upload = client.post(
            "/api/files", files={"file": ("x.png", image_bytes())}, headers=headers
        )
        assert upload.status_code == 200, upload.text
        response = client.post("/api/jobs", json=job_payload(), headers=headers)
        job = complete(config, fake, app.state.service, response.json())
        file_id = job["outputs"][0]["id"]
        download = client.get(f"/api/files/{file_id}?download=true")
        assert "attachment" in download.headers["content-disposition"]
        assert download.headers["cache-control"] == "no-store"
        assert client.delete(f"/api/jobs/{job['id']}/files", headers=headers).json()["deleted"]
        assert client.get(f"/api/files/{file_id}").status_code == 404
        assert client.post("/api/logout", headers=headers).status_code == 200
        assert client.get("/api/jobs").status_code == 401


def test_shared_files_can_be_cleaned_after_both_jobs_request_cleanup(setup):
    config, fake, service = setup
    photo = service.upload(image_bytes(), "a.png")
    one = service.submit(
        job_payload(workflow="qwen", target_id=photo["id"], reference_id=photo["id"])
    )
    two = service.submit(
        job_payload(workflow="qwen", target_id=photo["id"], reference_id=photo["id"])
    )
    one = complete(config, fake, service, one)
    two = complete(config, fake, service, two)
    first = service.delete_job_files(one["id"])
    assert not first["deleted"]
    assert any("引用" in (item["error"] or "") for item in first["results"])
    assert service.delete_job_files(two["id"])["deleted"]
    assert service.delete_job_files(one["id"])["deleted"]
    assert not (config.comfy_dir / "input" / "minimax-mobile" / photo["name"]).exists()


def test_delete_permission_failure_is_retryable_and_preserves_other_files(setup, monkeypatch):
    config, fake, service = setup
    job = complete(config, fake, service, service.submit(job_payload()))
    path = service.file_path(job["outputs"][0]["id"])
    other = config.comfy_dir / "output" / "unrelated.png"
    other.write_bytes(b"keep")
    unlink = Path.unlink

    def denied(self, *args, **kwargs):
        if self == path:
            raise PermissionError("denied")
        return unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", denied)
        result = service.delete_job_files(job["id"])
    assert not result["deleted"]
    assert service.get_job(job["id"])["status"] == "delete_failed"
    assert path.exists()
    assert service.delete_job_files(job["id"])["deleted"]
    assert other.read_bytes() == b"keep"


def test_invalid_success_reply_is_unknown_and_cannot_delete(setup, monkeypatch):
    _, fake, service = setup
    original = fake.request
    monkeypatch.setattr(
        fake,
        "request",
        lambda method, path, payload=None: (
            {"prompt_id": str(uuid4())} if path == "/prompt" else original(method, path, payload)
        ),
    )
    job = service.submit(job_payload())
    assert job["status"] == "unknown"
    with pytest.raises(ValueError):
        service.delete_job_files(job["id"])


def test_completed_files_recover_when_comfy_history_disappears(setup):
    config, fake, service = setup
    job = service.submit(job_payload())
    folder = config.comfy_dir / "output" / "minimax-mobile" / job["id"]
    folder.mkdir(parents=True)
    (folder / "result_00001_.png").write_bytes(image_bytes())
    fake.queue["queue_pending"] = []
    service.refresh()
    recovered = service.get_job(job["id"])
    assert recovered["outputs"]
    assert recovered["status"] == "unknown"
    assert len(fake.sent) == 1


def test_output_history_cannot_register_unrelated_files(setup):
    _, fake, service = setup
    job = service.submit(job_payload())
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "1": {"images": [{"type": "output", "subfolder": "other", "filename": "secret.png"}]}
        },
    }
    service.refresh()
    assert service.get_job(job["id"])["outputs"] == []


def test_api_limits_and_host_protection(setup):
    config, fake, _ = setup
    config.max_bytes = 100
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get("/api/session", headers={"Host": "evil.test"}).status_code == 400
        assert (
            client.post(
                "/api/login",
                json={"password": "test-password"},
                headers={"Origin": "https://evil.test"},
            ).status_code
            == 403
        )
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        response = client.post(
            "/api/files", files={"file": ("big.png", b"x" * 100000)}, headers={"X-CSRF-Token": csrf}
        )
        assert response.status_code == 413
        assert client.get("/api/health").json()["comfy_available"]
        fake.fail = True
        assert not client.get("/api/health").json()["comfy_available"]


def test_phone_photo_is_resized_to_safe_inference_size(setup):
    config, _, service = setup
    config.max_pixels = 24_000_000
    photo = service.upload(image_bytes((4000, 3000), "JPEG"), "phone.jpg")
    assert (photo["width"], photo["height"]) == (1024, 768)
    with Image.open(service.file_path(photo["id"])) as decoded:
        assert decoded.size == (1024, 768)
        assert not decoded.info.get("exif")


def test_password_rotation_invalidates_existing_sessions(setup):
    config, fake, service = setup
    token, _ = service.new_session()
    assert service.session(token)
    config.password = "new-password"
    replacement = MobileService(config, fake)
    assert replacement.session(token) is None


def test_unused_uploads_can_be_recovered_after_refresh(setup):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        photo = client.post(
            "/api/files",
            files={"file": ("phone.png", image_bytes())},
            headers={"X-CSRF-Token": csrf},
        ).json()
        assert photo["id"] in [item["id"] for item in client.get("/api/files").json()["files"]]


def test_network_submission_does_not_lock_reads_or_duplicate_submit(setup, monkeypatch):
    import threading

    _, fake, service = setup
    entered, release = threading.Event(), threading.Event()
    original = fake.request

    def delayed(method, path, payload=None):
        if path == "/prompt":
            entered.set()
            assert release.wait(3)
        return original(method, path, payload)

    monkeypatch.setattr(fake, "request", delayed)
    payload = job_payload()
    result = []
    worker = threading.Thread(target=lambda: result.append(service.submit(payload)))
    worker.start()
    try:
        assert entered.wait(1)
        reader_done = threading.Event()

        def read():
            assert service.submit(payload)["status"] == "submitting"
            assert service.list_jobs()
            reader_done.set()

        reader = threading.Thread(target=read)
        reader.start()
        assert reader_done.wait(1), "网络操作持有数据库锁"
    finally:
        release.set()
        worker.join(3)
        if "reader" in locals():
            reader.join(3)
    assert len(fake.sent) == 1
    assert result[0]["status"] == "queued"


def test_password_can_be_changed_in_app_and_survives_restart(setup):
    config, fake, service = setup
    config.password_file = config.data_dir / ".env.local"
    config.password_file.write_text("EXISTING=value\nMOBILE_PASSWORD=test-password\n")
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        old_cookie = client.cookies.get("mobile_session")
        reply = client.post(
            "/api/password", json={"password": "好记的画室口令"}, headers={"X-CSRF-Token": csrf}
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["authenticated"]
        assert reply.json()["csrf_token"] != csrf
        assert "Max-Age=2592000" in reply.headers["set-cookie"]
        assert service.session(old_cookie) is None
        assert client.get("/api/jobs").status_code == 200
        assert "EXISTING=value" in config.password_file.read_text()
        from dotenv import dotenv_values

        assert dotenv_values(config.password_file)["MOBILE_PASSWORD"] == "好记的画室口令"
        assert config.password_file.stat().st_mode & 0o777 == 0o600
        assert client.post("/api/login", json={"password": "test-password"}).status_code == 401
        assert client.post("/api/login", json={"password": "好记的画室口令"}).status_code == 200


def test_password_change_validation_and_expiration(setup, monkeypatch):

    config, fake, service = setup
    config.password_file = config.data_dir / ".env.local"
    for value in ("short", "six\nlines", "  spaces ", "x" * 129):
        with pytest.raises(ValueError):
            service.change_password(value)
    config.clock = lambda: 1000
    token, _ = service.new_session()
    config.clock = lambda: 1000 + 29 * 86400
    assert service.session(token)
    config.clock = lambda: 1000 + 31 * 86400
    assert service.session(token) is None


def test_password_rotation_cannot_race_with_old_password_login(setup, monkeypatch):
    import threading

    config, fake, _ = setup
    config.password_file = config.data_dir / ".env.local"
    config.password_file.write_text("MOBILE_PASSWORD=test-password\n")
    app = create_app(config, fake, poll=False)
    service = app.state.service
    entered, release, rotating, rotated = [threading.Event() for _ in range(4)]
    original = service.new_session
    result = []
    with TestClient(app) as client:

        def login():
            result.append(client.post("/api/login", json={"password": "test-password"}))

        # 同步路由在线程池执行，按调用顺序暂停首次会话创建。
        first = True

        def first_session():
            nonlocal first
            if first:
                first = False
                entered.set()
                assert release.wait(3)
            return original()

        monkeypatch.setattr(service, "new_session", first_session)
        login_thread = threading.Thread(target=login)
        login_thread.start()
        assert entered.wait(1)

        def rotate():
            rotating.set()
            service.change_password("new-password")
            rotated.set()

        change_thread = threading.Thread(target=rotate)
        change_thread.start()
        try:
            assert rotating.wait(1)
            rotated.wait(0.2)
        finally:
            release.set()
            login_thread.join(3)
            change_thread.join(3)
        assert result[0].status_code == 200
        old_token = result[0].cookies.get("mobile_session")
        assert service.session(old_token) is None
