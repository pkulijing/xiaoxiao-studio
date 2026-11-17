"""任务用途隔离覆盖 HTTP、后台输出与共享素材。"""

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.origins import Origins
from tests.test_mobile_service import complete, image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.mark.parametrize("invalid", [[], {}, None, "all", "invalid", 42])
def test_submission_origin_rejects_untrusted_websocket_values(invalid):
    with pytest.raises(ValueError, match="任务用途"), Origins.using(invalid):
        pytest.fail("无效用途不能进入任务创建")


def test_origins_filter_before_paging_and_outputs_inherit_after_request(setup):
    config, fake, service = setup
    user_file = service.upload(image_bytes(), "user.png")
    user_job = service.submit(job_payload())
    with service.origins.using("development"):
        dev_file = service.upload(image_bytes(), "dev.png")
        dev_job = service.submit(job_payload(workflow="i2i", target_id=user_file["id"]))
    complete(config, fake, service, dev_job)
    output = service.get_job(dev_job["id"])["outputs"][0]
    assert output["origin"] == "development"
    assert service.get_job(user_job["id"])["origin"] == "user"
    assert service.jobs_page()["total"] == 1
    assert service.jobs_page(origin="development")["total"] == 1
    assert service.jobs_page(origin="all")["total"] == 2
    assert [j["id"] for j in service.active_jobs(visible_only=True, origin="user")] == [
        user_job["id"]
    ]
    assert {f["id"] for f in service.assets_page()["assets"]} == {user_file["id"]}
    assert service.assets_page()["assets"][0]["job_ids"] == []
    assert {f["id"] for f in service.assets_page(origin="development")["assets"]} == {
        dev_file["id"],
        output["id"],
    }
    assert [f["id"] for f in service.unused_uploads(origin="development")] == [dev_file["id"]]
    with pytest.raises(ValueError):
        service.jobs_page(origin="invalid")


@pytest.mark.parametrize("media_type", ["image/png", "audio/wav", "video/mp4"])
def test_media_filters_and_task_reclassification_survive_late_output(setup, media_type):
    _, _, service = setup
    job = service.submit(job_payload())
    service.origins.change("jobs", [job["id"]], "development")
    # 工作线程中的旧快照不能覆盖用户刚调整的来源。
    service._save(job)
    output = service._register(
        "output",
        f"{job['id']}/result",
        0,
        0,
        media_type,
        origin=service.origins.job_origin(job["id"]),
    )
    assert output["origin"] == "development"
    assert service.assets_page(media_type=media_type.split("/")[0])["total"] == 0
    assert (
        service.assets_page(media_type=media_type.split("/")[0], origin="development")["total"] == 1
    )


def test_reclassification_changes_exclusive_outputs_and_preserves_shared_inputs(setup):
    config, fake, service = setup
    image = service.upload(image_bytes(), "user.png")
    job = service.submit(job_payload(workflow="i2i", target_id=image["id"]))
    job = complete(config, fake, service, job)
    output = job["outputs"][0]
    result = service.origins.change("jobs", [job["id"], "missing"], "development")
    assert [r["status"] for r in result["results"]] == ["changed", "failed"]
    assert service.get_job(job["id"])["outputs"][0]["origin"] == "development"
    assert service._file(image["id"])["origin"] == "user"
    service.origins.change("jobs", [job["id"]], "user")
    assert service._file(output["id"])["origin"] == "user"
    service.submit(job_payload(workflow="i2i", target_id=output["id"]))
    service.origins.change("jobs", [job["id"]], "development")
    assert service._file(output["id"])["origin"] == "user"


def test_http_origin_marking_validation_and_restart(setup):
    config, fake, old = setup
    old.close()
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"x-csrf-token": csrf, "X-MiniMax-Origin": "development"}
        file = client.post(
            "/api/files", files={"file": ("test.png", image_bytes())}, headers=headers
        ).json()
        assert file["origin"] == "development"
        job = client.post("/api/jobs", json=job_payload(), headers=headers).json()
        assert job["origin"] == "development"
        assert client.get("/api/jobs").json()["total"] == 0
        assert client.get("/api/jobs/active").json()["jobs"] == []
        assert client.get("/api/jobs?origin=development").json()["total"] == 1
        assert client.get("/api/assets?origin=development").json()["total"] == 1
        assert client.get("/api/jobs?origin=bad").status_code == 422
        assert (
            client.post(
                "/api/jobs", json=job_payload(), headers={**headers, "X-MiniMax-Origin": "bad"}
            ).status_code
            == 422
        )
        changed = client.post(
            "/api/origins",
            headers=headers,
            json={"kind": "jobs", "ids": [job["id"]], "origin": "user"},
        )
        assert changed.json()["results"][0]["status"] == "changed"
    restored = create_app(config, fake, poll=False)
    with TestClient(restored) as client:
        client.post("/api/login", json={"password": "test-password"})
        assert client.get("/api/jobs").json()["total"] == 1
        assert client.get("/api/assets").json()["total"] == 0


def test_result_naming_counts_follow_resource_origin(setup):
    config, fake, service = setup
    user = complete(config, fake, service, service.submit(job_payload()))
    with service.origins.using("development"):
        dev = service.submit(job_payload(prompt="开发测试图片"))
    complete(config, fake, service, dev)
    assert service.result_names.status(origin="user")["total"] == 1
    assert service.result_names.status(origin="development")["total"] == 1
    assert service.result_names.status(origin="all")["total"] == 2
    service.origins.change("jobs", [user["id"]], "development")
    assert service.result_names.status(origin="user")["total"] == 0
