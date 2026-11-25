from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import job_payload
from tests.test_mobile_service import setup as setup


def test_resource_status_release_and_submission_from_real_http_entry(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    with TestClient(app) as client:
        assert client.get("/api/gpu").status_code == 401
        assert client.post("/api/gpu/release").status_code == 401
        login = client.post("/api/login", json={"password": config.password}).json()
        assert client.get("/api/gpu").json()["state"] == "idle"
        assert client.post("/api/gpu/release").status_code == 403
        headers = {"x-csrf-token": login["csrf_token"], "X-MiniMax-Origin": "development"}
        assert client.post("/api/gpu/release", headers=headers).json()["state"] == "idle"
        response = client.post("/api/jobs", json=job_payload(), headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["origin"] == "development"
        assert client.get("/api/gpu").json()["state"] == "running"
        assert client.post("/api/gpu/release", headers=headers).status_code == 409
        assert len(gateway.sent) == 1


def test_release_failure_is_visible_and_retryable_without_http_500(setup, monkeypatch):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    service = app.state.service
    adapter = service.gpu.backends["comfy"]
    monkeypatch.setattr(adapter, "snapshot", lambda: {"state": "cached"})
    monkeypatch.setattr(adapter, "release", lambda: (_ for _ in ()).throw(RuntimeError("超时")))
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": config.password}).json()
        response = client.post("/api/gpu/release", headers={"x-csrf-token": login["csrf_token"]})
        assert response.status_code == 409
        assert "超时" in response.json()["detail"]
        assert client.get("/api/gpu").json()["state"] == "release_failed"
