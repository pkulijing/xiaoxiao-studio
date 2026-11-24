"""SenseNova 网站提交、开发来源与持久化的主入口验证。"""

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_h3_image import complete_h3
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.mark.parametrize("correction", [False, True])
@pytest.mark.parametrize("workflow,second", [("sensenova", False), ("i2i", False), ("i2i", True)])
def test_http_generation_edit_history_and_recovery(setup, workflow, second, correction):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        login = client.post("/api/login", json={"password": "test-password"})
        headers = {"X-CSRF-Token": login.json()["csrf_token"], "X-MiniMax-Origin": "development"}
        payload = job_payload(workflow=workflow, self_correction=correction)
        if workflow == "i2i":
            photo = client.post(
                "/api/files", files={"file": ("a.png", image_bytes())}, headers=headers
            ).json()
            payload.update(edit_model="sensenova", target_id=photo["id"])
            if second:
                ref = client.post(
                    "/api/files", files={"file": ("b.png", image_bytes())}, headers=headers
                ).json()
                payload["reference_id"] = ref["id"]
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["origin"] == "development"
        assert job["self_correction"] is correction
        assert job["fast"] is True
        assert "graph" not in job
        assert ("review" in fake.sent[-1]["prompt"]) is correction
        assert client.post("/api/jobs", json=payload, headers=headers).json()["id"] == job["id"]
        assert len(fake.sent) == 1
        completed = complete_h3(config, fake, client.app.state.service, job)
        assert completed["status"] == "completed"
        assert len(completed["outputs"]) == 1
        assert completed["outputs"][0]["origin"] == "development"
        history = client.app.state.service.jobs_page(
            workflow="image_generation" if workflow == "sensenova" else "i2i", origin="development"
        )
        assert history["total"] == 1
        assert client.app.state.service.jobs_page()["total"] == 0
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["self_correction"] is correction
    restored.close()


@pytest.mark.parametrize(
    "payload",
    [
        {"workflow": "z_image", "self_correction": True},
        {"workflow": "sensenova", "self_correction": "false"},
        {"workflow": "tts", "self_correction": True},
    ],
)
def test_invalid_correction_rejected_before_gpu_yield(setup, monkeypatch, payload):
    _, fake, service = setup
    calls = []
    monkeypatch.setattr(
        service.voice_calls, "yield_for_task", lambda validate: (validate(), calls.append(True))
    )
    with pytest.raises(ValueError):
        service.submit(job_payload(**payload))
    assert calls == []
    assert fake.sent == []


def test_correction_failure_is_not_completed_with_first_draft(setup):
    _, fake, service = setup
    job = service.submit(job_payload(workflow="sensenova", self_correction=True))
    fake.queue["queue_pending"] = []
    fake.records[job["id"]] = {
        "status": {
            "completed": False,
            "status_str": "error",
            "messages": [["execution_error", {"exception_message": "review failed"}]],
        },
        "outputs": {},
    }
    service.refresh()
    assert service.get_job(job["id"])["status"] == "failed"
    assert service.get_job(job["id"])["outputs"] == []
