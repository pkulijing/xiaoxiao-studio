"""逐轮诊断的隔离存储、清理和删除契约。"""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup


def voice_job(service, job_id="call", status="completed"):
    job = {"id": job_id, "workflow": "voice_chat", "status": status}
    service.db.execute(
        "INSERT INTO jobs(id,body,status) VALUES(?,?,?)", (job_id, json.dumps(job), status)
    )
    service.db.commit()
    return job


def test_sequence_scrubbing_and_error_safety(setup):
    _, _, service = setup
    voice_job(service)
    store = service.voice_diagnostics

    def record(index):
        return store.record(
            "call",
            "turn",
            {
                "kind": "chunk",
                "request_id": "req",
                "index": index,
                "authorization": "secret",
                "reasoning_content": "hidden",
                "headers": {"x-api-key": "secret"},
                "error": "Authorization: Bearer secret sk-abcdefghijklmnop",
            },
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(record, range(20)))
    result = store.read("call")
    events = result["turns"][0]["requests"][0]["events"]
    assert [e["sequence"] for e in events] == list(range(1, 21))
    assert "secret" not in json.dumps(result)
    assert "hidden" not in json.dumps(result)
    assert all(e["received_at"] == 1700000000 for e in events)


def test_delete_blocks_late_writes_and_files_only_preserves(setup):
    _, _, service = setup
    job = voice_job(service)
    store = service.voice_diagnostics
    event = {"kind": "end", "request_id": "req", "status": "complete"}
    assert store.record("call", "turn", event)
    service.delete_job_files("call")
    assert store.read("call")["turns"]
    assert service.delete_jobs(["call"])["results"][0]["deleted"]
    assert not store.record("call", "turn", event)
    assert service.db.execute("SELECT count(*) FROM voice_diagnostic_requests").fetchone()[0] == 0
    with pytest.raises(KeyError):
        store.read("call")
    job = voice_job(service, "active", "running")
    assert store.record("active", "turn", event)
    assert service.delete_jobs([job["id"]])["results"][0]["pending"]
    assert not store.record("active", "turn", event)
    assert service.db.execute("SELECT count(*) FROM voice_diagnostic_requests").fetchone()[0] == 0


def test_retention_truncation_and_active_protection(setup):
    config, _, service = setup
    voice_job(service)
    voice_job(service, "active", "running")
    store = service.voice_diagnostics
    store.MAX_REQUEST_BYTES = 250
    assert store.record("call", "t", {"kind": "request", "request_id": "req", "body": "a" * 400})
    request = store.read("call")["turns"][0]["requests"][0]
    assert request["truncated"] and not request["events"]
    store.record("active", "t", {"kind": "request", "request_id": "live"})
    config.clock = lambda: 1700000000 + 31 * 86400
    store.prune()
    assert store.read("call")["turns"][0]["requests"][0]["cleaned"]
    assert store.read("active")["turns"][0]["requests"][0]["events"]
    store.MAX_TOTAL_BYTES = 0
    store.prune()
    assert store.read("active")["turns"][0]["requests"][0]["events"]


def test_api_auth_old_record_download_and_deleted_access(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    with TestClient(app) as client:
        service = app.state.service
        voice_job(service)
        url = "/api/voice-calls/call/diagnostics"
        assert client.get(url).status_code == 401
        client.post("/api/login", json={"password": config.password})
        assert client.get(url).json() == {"turns": [], "retention_days": 30}
        service.voice_diagnostics.record("call", "turn", {"kind": "request", "request_id": "req"})
        response = client.get(url + "?download=true")
        assert response.headers["content-type"].startswith("application/json")
        assert "attachment" in response.headers["content-disposition"]
        assert client.get(url + "?turn_id=other").json()["turns"] == []
        service.delete_jobs(["call"])
        assert client.get(url).status_code == 404


def test_capacity_marks_live_request_without_evicting_it(setup):
    _, _, service = setup
    voice_job(service, status="running")
    store = service.voice_diagnostics
    store.MAX_TOTAL_BYTES = 400
    assert store.record("call", "t", {"kind": "request", "request_id": "a", "body": "a" * 100})
    assert store.record("call", "t", {"kind": "chunk", "request_id": "a", "body": "b" * 300})
    result = store.read("call")["turns"][0]["requests"][0]
    assert result["truncated"] and len(result["events"]) == 1
    assert (
        service.db.execute("SELECT sum(bytes) FROM voice_diagnostic_requests").fetchone()[0] <= 400
    )


def test_delete_diagnostic_failure_is_retryable_and_late_writes_stay_blocked(setup, monkeypatch):
    import sqlite3

    _, _, service = setup
    voice_job(service)
    store = service.voice_diagnostics
    event = {"kind": "request", "request_id": "req"}
    store.record("call", "t", event)
    delete = store.delete

    def fail(_):
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(store, "delete", fail)
    response = service.delete_jobs(["call"])["results"][0]
    assert not response["deleted"] and "诊断删除失败" in response["error"]
    assert service.get_job("call")["delete_outputs_pending"]
    assert not store.record("call", "t", event)
    monkeypatch.setattr(store, "delete", delete)
    assert service.delete_jobs(["call"])["results"][0]["deleted"]
    assert service.db.execute("SELECT count(*) FROM voice_diagnostic_events").fetchone()[0] == 0


def test_invalid_record_does_not_raise_or_leave_partial_request(setup):
    _, _, service = setup
    voice_job(service)
    assert not service.voice_diagnostics.record(
        "call", "t", {"kind": "request", "request_id": "req", "value": object()}
    )
    assert service.voice_diagnostics.read("call")["turns"] == []


def test_storage_failure_rolls_back_partial_request(setup):
    _, _, service = setup
    voice_job(service)
    service.db.execute(
        "CREATE TRIGGER fail_event BEFORE INSERT ON voice_diagnostic_events BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
    )
    assert not service.voice_diagnostics.record(
        "call", "t", {"kind": "request", "request_id": "req"}
    )
    service.db.execute("DROP TRIGGER fail_event")
    assert service.voice_diagnostics.read("call")["turns"] == []
    assert service.voice_diagnostics.record("call", "t", {"kind": "request", "request_id": "req"})


def test_finished_request_in_active_call_expires_but_current_request_survives(setup):
    config, _, service = setup
    voice_job(service, status="running")
    store = service.voice_diagnostics
    store.record("call", "t", {"kind": "end", "request_id": "finished", "status": "completed"})
    store.record("call", "t", {"kind": "request", "request_id": "current"})
    config.clock = lambda: 1700000000 + 31 * 86400
    store.prune()
    requests = store.read("call")["turns"][0]["requests"]
    assert requests[0]["cleaned"] and not requests[1]["cleaned"]


def test_diagnostics_startup_failure_keeps_service_available(setup, monkeypatch):
    import sqlite3

    from minimax.mobile_service import MobileService
    from minimax.voice_diagnostics import VoiceDiagnostics

    config, gateway, _ = setup

    def fail(self):
        raise sqlite3.OperationalError("diagnostics unavailable")

    monkeypatch.setattr(VoiceDiagnostics, "_initialize", fail)
    service = MobileService(config, gateway)
    try:
        assert not service.voice_diagnostics.available
        assert not service.voice_diagnostics.record("missing", "t", {"request_id": "req"})
        assert service.list_jobs() == []
    finally:
        service.close()
