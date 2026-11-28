"""持久等待、幂等提交和派发交接的行为契约。"""

import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup
from tests.test_segmented_head_swap import complete_segment, mock_media
from tests.test_segmented_head_swap import segmented as segmented


def block(service):
    from minimax.gpu_coordinator import GpuBusyError

    original = service.gpu.prepare

    def busy(*args, **kwargs):
        raise GpuBusyError("测试运行时正在生成")

    service.gpu.prepare = busy
    return original


def test_waiting_survives_restart_and_dispatches_once_with_original_seed_origin(setup):
    config, fake, service = setup
    block(service)
    target = service.upload(image_bytes(), "input.png")
    payload = job_payload(workflow="i2i", target_id=target["id"])
    with service.origins.using("development"):
        job = service.submit(payload)
    assert job["status"] == "waiting"
    assert job["queue_position"] == 1
    assert service.active_jobs() == []
    assert service.active_jobs(include_waiting=True)[0]["id"] == job["id"]
    assert service.submit(payload)["seed"] == job["seed"]
    assert not service.delete_assets([target["id"]])["results"][0]["deleted"]
    restarted = MobileService(config, fake)
    restarted.refresh()
    assert len(fake.sent) == 1
    accepted = restarted.get_job(job["id"])
    assert accepted["status"] == "queued"
    assert accepted["seed"] == job["seed"]
    assert accepted["origin"] == "development"
    restarted.refresh()
    assert len(fake.sent) == 1


def test_fifo_cancellation_releases_inputs_and_never_sends_cancelled_job(setup):
    _, fake, service = setup
    original = block(service)
    target = service.upload(image_bytes(), "input.png")
    first = service.submit(job_payload(workflow="i2i", target_id=target["id"]))
    second = service.submit(job_payload())
    third = service.submit(job_payload())
    assert [first["queue_position"], second["queue_position"], third["queue_position"]] == [1, 2, 3]
    assert service.task_queue.cancel(first["id"])["status"] == "cancelled"
    assert service.delete_assets([target["id"]])["results"][0]["deleted"]
    service.gpu.prepare = original
    service.refresh()
    assert [item["prompt_id"] for item in fake.sent] == [second["id"], third["id"]]
    assert service.submit({"id": first["id"]})["status"] == "cancelled"
    with pytest.raises(ValueError, match="等待"):
        service.task_queue.cancel(second["id"])


def test_second_submit_persists_while_first_is_preparing_and_can_cancel(setup):
    _, fake, service = setup
    entered, leave = threading.Event(), threading.Event()
    original = service.gpu.prepare

    def slow(*args, **kwargs):
        entered.set()
        assert leave.wait(5)
        return original(*args, **kwargs)

    service.gpu.prepare = slow
    first, second = job_payload(), job_payload()
    results = []
    thread = threading.Thread(target=lambda: results.append(service.submit(first)))
    thread.start()
    try:
        assert entered.wait(5)
        job = service.submit(second)
        assert job["status"] == "waiting"
        assert job["queue_position"] == 2
        assert service.task_queue.cancel(first["id"])["status"] == "cancelled"
    finally:
        leave.set()
        thread.join(5)
    assert not thread.is_alive()
    assert [item["prompt_id"] for item in fake.sent] == [second["id"]]
    assert service.get_job(first["id"])["status"] == "cancelled"


def test_deleting_waiting_never_later_starts_it(setup):
    _, fake, service = setup
    original = block(service)
    job = service.submit(job_payload())
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    service.gpu.prepare = original
    service.refresh()
    assert fake.sent == []


def test_invalid_submission_never_waits_or_releases_gpu(setup):
    _, fake, service = setup
    block(service)
    with pytest.raises(ValueError):
        service.submit(job_payload(prompt=""))
    assert service.active_jobs(include_waiting=True) == []
    assert fake.sent == []


def test_unknown_sent_submission_is_not_resent_after_restart(setup):
    config, fake, service = setup
    original = fake.request

    def uncertain(method, path, payload=None):
        if path == "/prompt":
            original(method, path, payload)
            raise ValueError("响应不明确")
        return original(method, path, payload)

    fake.request = uncertain
    job = service.submit(job_payload())
    assert job["status"] == "unknown"
    restarted = MobileService(config, fake)
    restarted.refresh()
    assert len(fake.sent) == 1


def test_running_segmented_swap_keeps_following_swap_and_image_waiting_until_parent_finishes(
    segmented, monkeypatch
):
    mock_media(monkeypatch)
    env = segmented
    first = env.service.submit(env.payload)
    second = env.service.submit({**env.payload, "id": str(uuid4())})
    image = env.service.submit(job_payload())
    assert first["status"] == "queued"
    assert (second["status"], second["queue_position"]) == ("waiting", 1)
    assert (image["status"], image["queue_position"]) == ("waiting", 2)
    assert len(env.fake.sent) == 1
    for index in range(3):
        first = complete_segment(env, first)
        assert env.service.get_job(image["id"])["status"] == "waiting"
        if index < 2:
            assert env.service.get_job(second["id"])["status"] == "waiting"
    assert first["status"] == "completed"
    second = env.service.get_job(second["id"])
    assert second["status"] == "queued"
    assert len(env.fake.sent) == 4
    assert env.fake.sent[-1]["prompt_id"] == second["segments"][0]["backend_id"]
    for _ in range(3):
        second = complete_segment(env, second)
    assert second["status"] == "completed"
    assert env.service.get_job(image["id"])["status"] == "queued"
    assert [item["prompt_id"] for item in env.fake.sent] == (
        [item["backend_id"] for item in first["segments"]]
        + [item["backend_id"] for item in second["segments"]]
        + [image["id"]]
    )


@pytest.mark.parametrize("ending", ["stop", "fail"])
def test_segmented_parent_stop_or_failure_advances_fifo(segmented, monkeypatch, ending):
    mock_media(monkeypatch)
    env = segmented
    first = env.service.submit(env.payload)
    image = env.service.submit(job_payload())
    second = env.service.submit({**env.payload, "id": str(uuid4())})
    assert image["status"] == second["status"] == "waiting"
    if ending == "stop":
        env.service.segmented_head_swap.action(first["id"], "stop")
        first = complete_segment(env, first)
    else:
        backend = first["segments"][0]["backend_id"]
        env.fake.records[backend] = {"status": {"status_str": "error", "completed": False}}
        env.fake.queue = {"queue_running": [], "queue_pending": []}
        env.service.refresh()
        first = env.service.get_job(first["id"])
    assert first["status"] == "failed"
    assert env.service.get_job(image["id"])["status"] == "queued"
    assert env.service.get_job(second["id"])["status"] == "waiting"
    assert [item["prompt_id"] for item in env.fake.sent] == [
        first["segments"][0]["backend_id"],
        image["id"],
    ]
    # 普通任务先结束后，下一条分段父任务才可取得整个流水线。
    env.fake.records[image["id"]] = {"status": {"status_str": "error", "completed": False}}
    env.fake.queue = {"queue_running": [], "queue_pending": []}
    env.service.refresh()
    second = env.service.get_job(second["id"])
    assert second["status"] == "queued"
    assert env.fake.sent[-1]["prompt_id"] == second["segments"][0]["backend_id"]


@pytest.mark.parametrize("blocked_state", ["unknown", "release_failed"])
def test_resource_uncertainty_or_failed_release_retains_waiting_until_recovered(
    setup, monkeypatch, blocked_state
):
    _, fake, service = setup
    state = {"value": "unknown" if blocked_state == "unknown" else "cached"}

    def release():
        if blocked_state == "release_failed" and state["value"] == "cached":
            raise RuntimeError("测试资源释放失败")
        state["value"] = "idle"

    monkeypatch.setitem(
        service.gpu.backends,
        "voice",
        SimpleNamespace(
            snapshot=lambda: {"state": state["value"], "error": "测试运行时状态未知"},
            release=release,
        ),
    )
    first = service.submit(job_payload())
    second = service.submit(job_payload())
    assert first["status"] == second["status"] == "waiting"
    assert service.get_job(first["id"])["waiting_reason"]
    service.refresh()
    assert fake.sent == []
    assert service.get_job(first["id"])["status"] == "waiting"
    state["value"] = "idle"
    if blocked_state == "release_failed":
        # 先显式核实释放；仅把运行时改为空闲不能绕过协调器记录的释放失败。
        service.refresh()
        assert fake.sent == []
        service.gpu.release()
    service.refresh()
    assert [item["prompt_id"] for item in fake.sent] == [first["id"], second["id"]]


def test_http_waiting_cancel_requires_login_csrf_and_same_origin_and_active_filters_origin(setup):
    config, fake, _ = setup
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        service = app.state.service
        block(service)
        with service.origins.using("development"):
            development = service.submit(job_payload())
        user = service.submit(job_payload())
        route = f"/api/jobs/{development['id']}/cancel"
        assert client.post(route).status_code == 401
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        assert client.post(route).status_code == 403
        headers = {"X-CSRF-Token": csrf}
        assert (
            client.post(route, headers={**headers, "Origin": "https://evil.test"}).status_code
            == 403
        )
        user_jobs = client.get("/api/jobs/active").json()["jobs"]
        assert [(item["id"], item["status"]) for item in user_jobs] == [(user["id"], "waiting")]
        development_jobs = client.get("/api/jobs/active?origin=development").json()["jobs"]
        assert [item["id"] for item in development_jobs] == [development["id"]]
        assert len(client.get("/api/jobs/active?origin=all").json()["jobs"]) == 2
        result = client.post(route, headers=headers)
        assert result.status_code == 200
        assert result.json()["status"] == "cancelled"
        assert "graph" not in result.json()
        assert client.get("/api/jobs/active?origin=development").json()["jobs"] == []
        assert client.post(route, headers=headers).json()["status"] == "cancelled"
        assert fake.sent == []
