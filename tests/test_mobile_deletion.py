"""作业移除与逐项图片删除契约。"""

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
        {"id": job["id"], "deleted": True, "error": None}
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
    assert service.get_job(job["id"])["status"] == "failed"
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
