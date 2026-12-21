"""Tests for GpuAgentService and FastAPI endpoints."""

import hashlib
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from minimax.gpu_agent_server import GpuAgentConfig, create_gpu_agent_app


class FakeGateway:
    def __init__(self, comfy_dir: Path):
        self.comfy_dir = comfy_dir
        self.queue_running = []
        self.queue_pending = []
        self.history = {}
        self.submitted = []
        self.cached_models = 0
        self.free_calls = 0

    def request(self, method, path, payload=None):
        if method == "GET" and path == "/system_stats":
            return {"system": {"os": "linux"}}
        if method == "GET" and path == "/object_info":
            return {}
        if method == "GET" and path == "/queue":
            return {"queue_running": self.queue_running, "queue_pending": self.queue_pending}
        if method == "GET" and path == "/minimax/gpu":
            return {
                "cached_models": self.cached_models,
                "reserved_bytes": 0,
                "allocated_bytes": 0,
                "allocator_backend": "cudaMallocAsync",
                "free_bytes": 20 * 1024**3,
                "total_bytes": 24 * 1024**3,
                "release_pending": False,
            }
        if method == "POST" and path == "/free":
            self.free_calls += 1
            self.cached_models = 0
            return {}
        if method == "POST" and path == "/prompt":
            task_id = payload["prompt_id"]
            self.submitted.append(payload)
            out_dir = self.comfy_dir / "output" / "minimax-agent" / task_id
            out_dir.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (64, 64), (10, 20, 30))
            name = "result_00001_.png"
            img.save(out_dir / name, format="PNG")
            self.history[task_id] = {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "8": {
                        "images": [
                            {
                                "filename": name,
                                "subfolder": f"minimax-agent/{task_id}",
                                "type": "output",
                            }
                        ]
                    }
                },
            }
            return {"prompt_id": task_id}
        if method == "GET" and path.startswith("/history/"):
            task_id = path.removeprefix("/history/")
            return {task_id: self.history[task_id]} if task_id in self.history else {}
        raise AssertionError(f"Unexpected gateway call: {method} {path}")


class FakeSoulxRunner:
    def __init__(self):
        self.calls = 0

    def run(self, image: Path, audio: Path, output: Path) -> Path:
        self.calls += 1
        output.mkdir(parents=True, exist_ok=True)
        dest = output / "video.mp4"
        dest.write_bytes(b"fake-mp4-data")
        return dest

    def release(self):
        pass

    def close(self):
        pass


class FakeTranscriber:
    def transcribe(self, path: Path) -> str:
        return "你好世界"


def _png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), (200, 100, 50)).save(buf, format="PNG")
    return buf.getvalue()


def _wav_bytes() -> bytes:
    import wave

    buf = BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 16000)
    return buf.getvalue()


def _make_client(tmp_path: Path, *, gateway=None, soulx_runner=None, transcriber=None):
    repo_root = Path(__file__).resolve().parents[1]
    comfy_dir = tmp_path / "comfy"
    comfy_dir.mkdir(parents=True, exist_ok=True)
    gateway = gateway or FakeGateway(comfy_dir)
    config = GpuAgentConfig(
        repo_root=repo_root,
        main_root=tmp_path / "main",
        comfy_dir=comfy_dir,
        state_dir=tmp_path / "state",
        token="secret-token",
        label="Test RTX 4090",
    )
    app = create_gpu_agent_app(
        config,
        gateway=gateway,
        soulx_runner=soulx_runner,
        transcriber=transcriber,
        poll=False,
    )
    return TestClient(app), gateway, config


def test_bearer_auth_and_health_capabilities_gpu(tmp_path):
    client, gateway, _ = _make_client(tmp_path)
    headers = {"Authorization": "Bearer secret-token"}

    assert client.get("/v1/health").status_code == 401
    assert client.get("/v1/health", headers={"Authorization": "Bearer wrong"}).status_code == 401

    health = client.get("/v1/health", headers=headers)
    assert health.status_code == 200
    assert health.json()["comfy_available"] is True
    assert health.json()["label"] == "Test RTX 4090"

    caps = client.get("/v1/capabilities", headers=headers)
    assert caps.status_code == 200
    assert {"audio", "music", "video", "motion_transfer", "lip_sync"} <= caps.json().keys()

    gateway.cached_models = 1
    gpu = client.get("/v1/gpu", headers=headers)
    assert gpu.status_code == 200
    assert gpu.json()["state"] == "cached"

    released = client.post("/v1/gpu/release", headers=headers)
    assert released.status_code == 200
    assert released.json()["state"] == "idle"
    assert gateway.free_calls == 1


def test_idempotent_comfy_job_and_artifact_download(tmp_path):
    client, gateway, _ = _make_client(tmp_path)
    headers = {"Authorization": "Bearer secret-token"}
    task_id = str(uuid4())
    payload = {
        "task_id": task_id,
        "workflow": "z_image",
        "params": {"prompt": "a red cat", "aspect": "square", "seed": 42},
        "inputs": {},
    }
    first = client.post("/v1/jobs", json=payload, headers=headers)
    assert first.status_code == 200
    assert first.json()["status"] == "queued"

    second = client.post("/v1/jobs", json=payload, headers=headers)
    assert second.status_code == 200
    assert len(gateway.submitted) == 1

    polled = client.get(f"/v1/jobs/{task_id}", headers=headers)
    assert polled.status_code == 200
    body = polled.json()
    assert body["status"] == "completed"
    artifact = body["artifacts"][0]

    dl = client.get(f"/v1/jobs/{task_id}/artifacts/{artifact['name']}", headers=headers)
    assert dl.status_code == 200
    assert dl.headers["x-artifact-sha256"] == artifact["sha256"]
    assert hashlib.sha256(dl.content).hexdigest() == artifact["sha256"]

    deleted = client.delete(f"/v1/jobs/{task_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_soulx_job_and_transcribe_and_gpu_busy(tmp_path):
    soulx = FakeSoulxRunner()
    client, gateway, _ = _make_client(tmp_path, soulx_runner=soulx, transcriber=FakeTranscriber())
    headers = {"Authorization": "Bearer secret-token"}

    png = _png_bytes()
    wav = _wav_bytes()
    png_sha = hashlib.sha256(png).hexdigest()
    wav_sha = hashlib.sha256(wav).hexdigest()

    assert client.head(f"/v1/blobs/{png_sha}", headers=headers).status_code == 404
    assert client.put(f"/v1/blobs/{png_sha}", content=png, headers=headers).status_code == 200
    assert client.head(f"/v1/blobs/{png_sha}", headers=headers).status_code == 200
    assert client.put(f"/v1/blobs/{wav_sha}", content=wav, headers=headers).status_code == 200

    asr = client.post(
        "/v1/transcribe", json={"sha256": wav_sha, "filename": "ref.wav"}, headers=headers
    )
    assert asr.status_code == 200
    assert asr.json() == {"text": "你好世界"}

    # Missing blob returns 409 missing_blob
    bad = client.post(
        "/v1/jobs",
        json={
            "task_id": str(uuid4()),
            "workflow": "lip_sync_soulx",
            "params": {},
            "inputs": {
                "target": {"sha256": "0" * 64, "filename": "a.png"},
                "reference": {"sha256": wav_sha, "filename": "b.wav"},
            },
        },
        headers=headers,
    )
    assert bad.status_code == 409
    assert bad.json()["error_type"] == "missing_blob"

    task_id = str(uuid4())
    submitted = client.post(
        "/v1/jobs",
        json={
            "task_id": task_id,
            "workflow": "lip_sync_soulx",
            "params": {},
            "inputs": {
                "target": {"sha256": png_sha, "filename": "a.png"},
                "reference": {"sha256": wav_sha, "filename": "b.wav"},
            },
        },
        headers=headers,
    )
    assert submitted.status_code == 200

    deadline = time.monotonic() + 5
    final = None
    while time.monotonic() < deadline:
        res = client.get(f"/v1/jobs/{task_id}", headers=headers).json()
        if res["status"] == "completed":
            final = res
            break
        time.sleep(0.05)
    assert final is not None
    assert soulx.calls == 1
    assert final["artifacts"][0]["name"] == "result_00001.mp4"

    # Busy guard when another job is queued in ComfyUI
    gateway.queue_running = [[0, str(uuid4()), {}, {}, []]]
    busy = client.post(
        "/v1/jobs",
        json={
            "task_id": str(uuid4()),
            "workflow": "lip_sync_soulx",
            "params": {},
            "inputs": {
                "target": {"sha256": png_sha, "filename": "a.png"},
                "reference": {"sha256": wav_sha, "filename": "b.wav"},
            },
        },
        headers=headers,
    )
    assert busy.status_code == 409
    assert busy.json()["error_type"] == "gpu_busy"
