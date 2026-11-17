import asyncio
import json
import threading
import time
from contextlib import suppress

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_comfy_progress import event
from tests.test_mobile_service import job_payload
from tests.test_mobile_service import setup as setup


def test_jobs_api_exposes_progress_without_persisting_it(setup):
    config, fake, original = setup
    app = create_app(config, fake, poll=False)
    service = app.state.service
    job = service.submit(job_payload())
    node = next(key for key, value in job["graph"].items() if "Sampler" in value["class_type"])
    with TestClient(app) as client:
        assert client.get("/api/jobs/active").status_code == 401
        client.post("/api/login", json={"password": "test-password"})
        service.progress.set_connected(True)
        service.progress.consume(event(3, 8, node=node, prompt_id=job["id"]))
        for endpoint in ("/api/jobs", "/api/jobs/active", f"/api/jobs/{job['id']}"):
            result = client.get(endpoint).json()
            public = result["jobs"][0] if "jobs" in result else result
            assert public["progress"]["value"] == 3
            assert "graph" not in public
        assert "progress" not in service.get_job(job["id"])
        job["status"] = "failed"
        service._save(job)
        service.progress.consume(event(4, 8, node=node, prompt_id=job["id"]))
        assert "progress" not in client.get(f"/api/jobs/{job['id']}").json()
    original.close()


def test_app_lifespan_subscribes_to_native_events_and_closes(setup, monkeypatch):
    from websockets.asyncio.server import serve

    config, fake, original = setup
    ready = threading.Event()
    stop = threading.Event()
    disconnected = threading.Event()
    server_info = {}
    job_info = {}

    async def handler(ws):
        try:
            await ws.send(json.dumps(event(prompt_id=job_info["id"], node=job_info["node"])))
            await ws.wait_closed()
        finally:
            disconnected.set()

    def run_server():
        async def run():
            async with serve(handler, "127.0.0.1", 0) as server:
                server_info["port"] = server.sockets[0].getsockname()[1]
                ready.set()
                while not stop.is_set():
                    await asyncio.sleep(0.01)

        asyncio.run(run())

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    assert ready.wait(3)
    try:
        config.comfy_url = f"http://127.0.0.1:{server_info['port']}"
        app = create_app(config, fake)
        # 本用例只运行本地 ComfyUI websocket；目录联网由独立 fixture 测试。
        monkeypatch.setattr(app.state.service.model_services, "start", lambda: None)
        job = app.state.service.submit(job_payload())
        job_info.update(id=job["id"], node=next(iter(job["graph"])))
        fake.queue = {"queue_running": [[0, job["id"]]], "queue_pending": []}
        with TestClient(app) as client:
            client.post("/api/login", json={"password": "test-password"})
            for _ in range(100):
                public = client.get(f"/api/jobs/{job['id']}").json()
                if public.get("progress", {}).get("value") == 13:
                    break
                time.sleep(0.02)
            assert public["progress"]["value"] == 13
            assert public["progress"]["connection"] == "connected"
        assert disconnected.wait(2)
    finally:
        stop.set()
        thread.join(timeout=3)
        with suppress(Exception):
            original.close()
    assert not thread.is_alive()
