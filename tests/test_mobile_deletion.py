"""作业移除与逐项图片删除契约。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as service_setup


@pytest.fixture
def setup(tmp_path):
    value = service_setup.__wrapped__(tmp_path)
    yield value
    value[2].close()


def test_hidden_unknown_survives_restart_and_keeps_internal_recovery(setup):
    config, fake, service = setup
    payload = job_payload()
    job = service.submit(payload)
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "unknown"
    assert service.delete_jobs([job["id"], job["id"]])["results"] == [
        {"id": job["id"], "deleted": True, "pending": True, "error": None, "file_results": []}
    ]
    assert service.jobs_page()["total"] == 0
    assert service.active_jobs(visible_only=True) == []
    assert len(service.active_jobs()) == 1
    assert service.submit(payload)["hidden"]
    assert len(fake.sent) == 1
    service.close()
    service = MobileService(config, fake)
    assert service.jobs_page()["total"] == 0
    fake.records[job["id"]] = {"status": {"status_str": "error", "messages": []}}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert service.get_job(job["id"])["hidden"]
    assert service.jobs_page()["jobs"] == []
    service.close()


def test_asset_batch_deletes_terminal_refs_but_protects_hidden_active(setup):
    _, _, service = setup
    image = service.upload(image_bytes(), "image.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    service.delete_jobs([job["id"]])
    other = service.upload(image_bytes(), "other.png")
    results = service.delete_assets([image["id"], other["id"], "missing"])["results"]
    assert [item["deleted"] for item in results] == [False, True, False]
    assert results[0]["error"]
    job["status"] = "completed"
    service._save(job)
    assets = service.assets_page()["assets"]
    assert assets[0]["can_delete"]
    assert assets[0]["job_ids"] == []
    assert service.delete_assets([image["id"], image["id"]])["results"][0]["deleted"]
    assert service.get_job(job["id"])["inputs"][0]["deleted"]
    assert service.delete_assets([image["id"]])["results"][0]["deleted"]


def test_hidden_during_submit_response_is_not_restored(setup):
    _, fake, service = setup
    original = fake.request

    def request(method, path, payload=None):
        if path == "/prompt":
            service.delete_jobs([payload["prompt_id"]])
        return original(method, path, payload)

    fake.request = request
    job = service.submit(job_payload())
    assert job["hidden"]
    assert job["status"] == "queued"
    assert service.jobs_page()["total"] == 0


def test_hidden_lost_job_releases_picture_without_deleting_it(setup):
    _, fake, service = setup
    image = service.upload(image_bytes(), "lost.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "unknown"
    service.delete_jobs([job["id"]])
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert service.file_path(image["id"]).exists()
    assert service.assets_page()["assets"][0]["can_delete"]
    assert service.delete_assets([image["id"]])["results"][0]["deleted"]
    assert service.submit({"id": job["id"]})["hidden"]
    assert len(fake.sent) == 1


@pytest.mark.parametrize(
    "condition", ["running", "pending", "history", "offline", "missing", "malformed", "visible"]
)
def test_unconfirmed_or_live_jobs_keep_picture_protected(setup, condition):
    _, fake, service = setup
    image = service.upload(image_bytes(), "protected.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    if condition != "visible":
        service.delete_jobs([job["id"]])
    if condition in {"running", "pending"}:
        fake.queue["queue_" + condition] = [[0, job["id"]]]
    elif condition == "history":
        fake.records[job["id"]] = {"status": {"completed": False}}
    elif condition == "offline":
        fake.fail = True
    elif condition == "missing":
        fake.queue = {}
    elif condition == "malformed":
        fake.queue = {"queue_running": [], "queue_pending": [[0]]}
    service.refresh()
    assert service.get_job(job["id"])["status"] in service.ACTIVE
    assert not service.delete_assets([image["id"]])["results"][0]["deleted"]
    assert service.file_path(image["id"]).exists()


def test_refresh_cannot_retire_a_submit_still_in_flight(setup):
    _, fake, service = setup
    image = service.upload(image_bytes(), "in-flight.png")
    original = fake.request

    def request(method, path, payload=None):
        if path == "/prompt":
            service.delete_jobs([payload["prompt_id"]])
            service.refresh()
            service.refresh()
            assert service.get_job(payload["prompt_id"])["status"] == "unknown"
            assert not service.delete_assets([image["id"]])["results"][0]["deleted"]
        return original(method, path, payload)

    fake.request = request
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    assert job["hidden"] and job["status"] == "queued"
    assert service.file_path(image["id"]).exists()


def test_snapshot_read_before_submit_finishes_cannot_release_picture(setup):
    _, fake, service = setup
    image = service.upload(image_bytes(), "queued.png")
    payload = job_payload(workflow="i2i", target_id=image["id"])
    entered, release = Event(), Event()
    original = fake.request
    future = None

    def request(method, path, body=None):
        if path == "/prompt":
            entered.set()
            assert release.wait(timeout=5)
            original(method, path, body)
            raise httpx.ReadTimeout("队列已接受，响应超时")
        if path == "/queue" and entered.is_set() and not release.is_set():
            snapshot = {"queue_running": [], "queue_pending": []}
            release.set()
            assert future is not None
            future.result(timeout=5)
            return snapshot
        return original(method, path, body)

    fake.request = request
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.submit, payload)
        try:
            assert entered.wait(timeout=5)
            service.delete_jobs([payload["id"]])
            service.refresh()
            assert service.get_job(payload["id"])["status"] == "unknown"
            assert not service.assets_page()["assets"][0]["can_delete"]
            service.refresh()
            assert service.get_job(payload["id"])["status"] == "queued"
        finally:
            release.set()


def test_missing_image_and_permission_failure_are_independent(setup, monkeypatch):
    _, _, service = setup
    missing = service.upload(image_bytes(), "missing.png")
    denied = service.upload(image_bytes(), "denied.png")
    service.file_path(missing["id"]).unlink()
    original = service._delete_file

    def remove(file_id):
        if file_id == denied["id"]:
            raise PermissionError("无权删除")
        return original(file_id)

    monkeypatch.setattr(service, "_delete_file", remove)
    results = service.delete_assets([denied["id"], missing["id"]])["results"]
    assert [item["deleted"] for item in results] == [False, True]
    assert service.file_path(denied["id"]).exists()


def test_output_deletion_keeps_other_outputs_and_rejects_video_and_symlink(setup, tmp_path):
    _, _, service = setup
    job = service.submit(job_payload())
    job["status"] = "completed"
    service._save(job)
    directory = service.roots["output"] / job["id"]
    directory.mkdir()
    (directory / "result_1.png").write_bytes(image_bytes())
    (directory / "result_2.png").write_bytes(image_bytes())
    service._collect_disk_outputs(job)
    outputs = service.get_job(job["id"])["outputs"]
    video = service._register("output", "movie.mp4", 1, 1, "video/mp4")
    outside = tmp_path / "outside.png"
    outside.write_bytes(image_bytes())
    (service.roots["input"] / "link.png").symlink_to(outside)
    link = service._register("input", "link.png", 1, 1)
    results = service.delete_assets([outputs[0]["id"], video["id"], link["id"]])["results"]
    assert [item["deleted"] for item in results] == [True, False, False]
    assert outside.exists()
    assert service.file_path(outputs[1]["id"]).exists()
    service._collect_disk_outputs(job)
    assert service._file(outputs[0]["id"])["deleted"]


@pytest.mark.parametrize("ids", [[], ["x"] * 101, [""], "wrong"])
def test_batch_bounds_are_validated_before_mutation(setup, ids):
    _, _, service = setup
    with pytest.raises(ValueError):
        service.delete_jobs(ids)
    with pytest.raises(ValueError):
        service.delete_assets(ids)


def test_deletion_api_auth_csrf_visibility_and_partial_results(setup):
    config, fake, service = setup
    job = service.submit(job_payload())
    service.close()
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.post("/api/jobs/delete", json={"ids": [job["id"]]}).status_code == 401
        login = client.post("/api/login", json={"password": config.password}).json()
        assert client.delete(f"/api/jobs/{job['id']}").status_code == 403
        headers = {"X-CSRF-Token": login["csrf_token"]}
        result = client.post(
            "/api/jobs/delete", json={"ids": [job["id"], "missing"]}, headers=headers
        )
        assert result.status_code == 200
        assert [item["deleted"] for item in result.json()["results"]] == [True, False]
        assert client.get(f"/api/jobs/{job['id']}").status_code == 404
        assert client.get("/api/jobs/active").json()["jobs"] == []
        assert client.get("/api/jobs").json()["total"] == 0
        assert (
            client.post("/api/assets/delete", json={"ids": []}, headers=headers).status_code == 422
        )
        assert (
            client.post("/api/assets/delete", json={"ids": ["missing"]}, headers=headers).json()[
                "results"
            ][0]["deleted"]
            is False
        )
        assert client.delete(f"/api/jobs/{job['id']}", headers=headers).json()["deleted"]


def output_job(service, count=0):
    job = service.submit(job_payload())
    job["status"] = "completed"
    service._save(job)
    directory = service.roots["output"] / job["id"]
    directory.mkdir()
    for index in range(count):
        (directory / f"result_{index}.png").write_bytes(image_bytes())
    service._collect_disk_outputs(job)
    return service.get_job(job["id"]), directory


@pytest.mark.parametrize("last_action", ["asset", "job"])
def test_last_output_removes_job_directory_but_not_roots(setup, last_action):
    _, _, service = setup
    job, directory = output_job(service, 2)
    first, second = job["outputs"]
    assert service.delete_assets([first["id"]])["results"][0]["deleted"]
    assert directory.is_dir()
    if last_action == "asset":
        assert service.delete_assets([second["id"]])["results"][0]["deleted"]
    else:
        assert service.delete_job_files(job["id"])["deleted"]
    assert not directory.exists()
    assert service.roots["output"].is_dir()
    assert service.roots["output"].parent.is_dir()


def test_missing_output_retry_prunes_empty_directories(setup):
    _, _, service = setup
    job, directory = output_job(service, 1)
    image = job["outputs"][0]
    service.file_path(image["id"]).unlink()
    (directory / "empty" / "nested").mkdir(parents=True)
    assert service.delete_assets([image["id"]])["results"][0]["deleted"]
    assert not directory.exists()
    assert service.delete_assets([image["id"]])["results"][0]["deleted"]


@pytest.mark.parametrize("status", ["submitting", "queued", "running", "unknown"])
def test_empty_directory_cleanup_retains_active_unknown_nonempty_and_foreign(setup, status):
    _, _, service = setup
    empty, empty_directory = output_job(service)
    (empty_directory / "empty" / "nested").mkdir(parents=True)
    _, kept = output_job(service)
    (kept / "notes.txt").write_text("未登记的文件也必须保留")
    active = service.submit(job_payload())
    active["status"] = status
    service._save(active)
    active_directory = service.roots["output"] / active["id"]
    active_directory.mkdir()
    foreign = service.roots["output"] / "11111111-1111-4111-8111-111111111111"
    foreign.mkdir()
    service.prune_empty_job_directories()
    assert not empty_directory.exists()
    assert kept.is_dir() and (kept / "notes.txt").exists()
    assert active_directory.is_dir()
    assert foreign.is_dir()
    assert service.get_job(empty["id"])["status"] == "completed"


def test_cleanup_does_not_follow_job_or_nested_symlinks(setup, tmp_path, caplog):
    _, _, service = setup
    _, directory = output_job(service)
    outside = tmp_path / "outside"
    outside.mkdir()
    (directory / "linked").symlink_to(outside, target_is_directory=True)
    _, linked_job = output_job(service)
    linked_job.rmdir()
    linked_job.symlink_to(outside, target_is_directory=True)
    service.prune_empty_job_directories()
    assert directory.is_dir()
    assert (directory / "linked").is_symlink()
    assert linked_job.is_symlink()
    assert outside.is_dir()
    assert "空目录" in caplog.text


def test_directory_permission_failure_is_reported_and_retryable(setup, monkeypatch):
    _, _, service = setup
    job, directory = output_job(service, 1)
    image = job["outputs"][0]
    original = Path.rmdir

    def rmdir(path):
        if path == directory:
            raise PermissionError("测试拒绝删除目录")
        return original(path)

    monkeypatch.setattr(Path, "rmdir", rmdir)
    result = service.delete_assets([image["id"]])["results"][0]
    assert not result["deleted"] and "目录" in result["error"]
    assert not service._file(image["id"])["deleted"]
    monkeypatch.setattr(Path, "rmdir", original)
    assert service.delete_assets([image["id"]])["results"][0]["deleted"]
    assert not directory.exists()


def test_cleanup_empty_job_without_registered_files_and_on_restart(setup):
    config, fake, service = setup
    job, directory = output_job(service)
    assert service.delete_job_files(job["id"])["deleted"]
    assert not directory.exists()
    _, legacy = output_job(service)
    service.close()
    restarted = MobileService(config, fake)
    assert not legacy.exists()
    restarted.close()


def test_hiding_terminal_job_prunes_only_its_empty_directory(setup):
    _, _, service = setup
    job, directory = output_job(service)
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert not directory.exists()
    kept_job, kept_directory = output_job(service, 1)
    assert service.delete_jobs([kept_job["id"]])["results"][0]["deleted"]
    assert not kept_directory.exists()


def test_empty_job_cleanup_reports_directory_failure_and_retries(setup, monkeypatch):
    _, _, service = setup
    job, directory = output_job(service)
    original = Path.rmdir

    def denied(path):
        if path == directory:
            raise PermissionError("拒绝回收空目录")
        return original(path)

    monkeypatch.setattr(Path, "rmdir", denied)
    result = service.delete_job_files(job["id"])
    assert not result["deleted"]
    assert "空作业目录" in result["results"][0]["error"]
    assert service.get_job(job["id"])["status"] == "delete_failed"
    monkeypatch.setattr(Path, "rmdir", original)
    assert service.delete_job_files(job["id"])["deleted"]
    assert not directory.exists()


def test_new_file_between_directory_scan_and_removal_is_retained(setup, monkeypatch):
    _, _, service = setup
    job, directory = output_job(service, 1)
    original = Path.rmdir

    def concurrent_file(path):
        if path == directory:
            (path / "late.txt").write_text("稍后写入的文件")
        return original(path)

    monkeypatch.setattr(Path, "rmdir", concurrent_file)
    assert service.delete_assets([job["outputs"][0]["id"]])["results"][0]["deleted"]
    assert (directory / "late.txt").read_text() == "稍后写入的文件"


def test_startup_directory_failure_warns_and_preserves_directory(setup, monkeypatch, caplog):
    config, fake, service = setup
    _, directory = output_job(service)
    original = Path.rmdir

    def denied(path):
        if path == directory:
            raise PermissionError("启动清理权限不足")
        return original(path)

    service.close()
    monkeypatch.setattr(Path, "rmdir", denied)
    restarted = MobileService(config, fake)
    try:
        assert directory.exists()
        assert "空目录回收失败" in caplog.text
        assert restarted.jobs_page()["total"] == 1
    finally:
        restarted.close()


def test_delete_job_preserves_original_referenced_by_another_job(setup):
    _, fake, service = setup
    job, directory = output_job(service, 1)
    output = job["outputs"][0]
    selected = service.reuse(output["id"])
    next_job = service.submit(job_payload(workflow="i2i", target_id=selected["id"]))
    assert selected["id"] == output["id"]
    result = service.delete_jobs([job["id"]])["results"][0]
    assert not result["deleted"] and not result["pending"]
    assert "引用" in result["file_results"][0]["error"]
    assert directory.exists()
    assert service.file_path(output["id"]).exists()
    assert not service.delete_assets([output["id"]])["results"][0]["deleted"]
    with pytest.raises(ValueError):
        service.delete_job_files(next_job["id"])
    # 只移除下游作业的输出，原图仍保留；待下游结束后来源作业可重试删除。
    next_job["status"] = "completed"
    service._save(next_job)
    assert service.delete_jobs([next_job["id"]])["results"][0]["deleted"]
    assert service.file_path(output["id"]).exists()
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert not directory.exists()
    assert len(fake.sent) == 2


def test_deleting_output_preserves_job_prompt_and_parameters(setup):
    _, _, service = setup
    job, _ = output_job(service, 1)
    assert service.delete_assets([job["outputs"][0]["id"]])["results"][0]["deleted"]
    kept = service.get_job(job["id"])
    assert not kept["hidden"]
    assert (kept["prompt"], kept["seed"], kept["status"]) == (
        job["prompt"],
        job["seed"],
        "completed",
    )


def test_active_job_delete_cleans_later_output_after_restart(setup):
    config, fake, service = setup
    image = service.upload(image_bytes(), "input.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    result = service.delete_jobs([job["id"]])["results"][0]
    assert result["deleted"] and result["pending"]
    assert service.get_job(job["id"])["delete_outputs_pending"]
    service.close()
    restarted = MobileService(config, fake)
    directory = restarted.roots["output"] / job["id"]
    directory.mkdir()
    (directory / "result_1.png").write_bytes(image_bytes())
    fake.records[job["id"]] = {"status": {"completed": True}, "outputs": {}}
    fake.queue = {"queue_running": [], "queue_pending": []}
    restarted.refresh()
    final = restarted.get_job(job["id"])
    assert final["hidden"] and not final["delete_outputs_pending"]
    assert final["outputs"] and all(item["deleted"] for item in final["outputs"])
    assert not directory.exists()
    assert restarted.file_path(image["id"]).exists()
    restarted.close()


def test_job_delete_failure_keeps_history_and_partial_results_for_retry(setup, monkeypatch):
    _, _, service = setup
    job, directory = output_job(service, 2)
    denied = job["outputs"][1]["id"]
    original = service._delete_file

    def remove(file_id):
        if file_id == denied:
            raise PermissionError("输出清理权限不足")
        return original(file_id)

    monkeypatch.setattr(service, "_delete_file", remove)
    result = service.delete_jobs([job["id"], "missing"])["results"]
    assert not result[0]["deleted"] and "权限" in result[0]["error"]
    assert any(item["deleted"] for item in result[0]["file_results"])
    assert not result[1]["deleted"]
    assert not service.get_job(job["id"])["hidden"]
    monkeypatch.setattr(service, "_delete_file", original)
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert not directory.exists()


def test_old_hidden_outputs_are_not_retroactively_deleted(setup):
    config, fake, service = setup
    job, directory = output_job(service, 1)
    service.db.execute("UPDATE jobs SET hidden=1 WHERE id=?", (job["id"],))
    service.db.commit()
    service.close()
    restarted = MobileService(config, fake)
    restarted.refresh()
    assert not restarted.get_job(job["id"])["delete_outputs_pending"]
    assert restarted.file_path(job["outputs"][0]["id"]).exists()
    assert directory.exists()
    restarted.close()


def test_job_delete_collects_broken_outputs_without_deleting_inputs(setup):
    _, _, service = setup
    image = service.upload(image_bytes(), "input.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    job["status"] = "failed"
    service._save(job)
    directory = service.roots["output"] / job["id"]
    directory.mkdir()
    (directory / "result_broken.png").write_bytes(b"broken")
    result = service.delete_jobs([job["id"]])["results"][0]
    assert result["deleted"]
    assert not directory.exists()
    assert service.file_path(image["id"]).exists()


def test_lost_deleted_job_cleans_corrupt_output_without_decoding(setup):
    _, fake, service = setup
    job = service.submit(job_payload())
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    service.delete_jobs([job["id"]])
    directory = service.roots["output"] / job["id"]
    directory.mkdir()
    (directory / "result_broken.png").write_bytes(b"broken")
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert not directory.exists()


def test_deferred_cleanup_failure_retries_after_restart(setup, monkeypatch):
    config, fake, service = setup
    job = service.submit(job_payload())
    service.delete_jobs([job["id"]])
    directory = service.roots["output"] / job["id"]
    directory.mkdir()
    (directory / "result_1.png").write_bytes(image_bytes())
    fake.records[job["id"]] = {"status": {"completed": True}, "outputs": {}}

    def denied(file_id):
        raise PermissionError("待修复的权限错误")

    monkeypatch.setattr(service, "_delete_file", denied)
    service.refresh()
    pending = service.get_job(job["id"])
    assert pending["hidden"] and pending["delete_outputs_pending"]
    assert pending["status"] == "delete_failed" and pending["error"]
    assert service.jobs_page()["total"] == 0
    assert directory.is_dir()
    service.close()
    reopened = MobileService(config, fake)
    try:
        reopened.refresh()
        cleaned = reopened.get_job(job["id"])
        assert cleaned["hidden"] and not cleaned["delete_outputs_pending"]
        assert cleaned["status"] == "deleted" and not directory.exists()
    finally:
        reopened.close()
