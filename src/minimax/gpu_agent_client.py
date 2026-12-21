"""HTTP + WebSocket client talking to a remote HomePC GPU Agent."""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import threading
from collections import OrderedDict
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from minimax.gpu_agent_protocol import (
    ERROR_GPU_BUSY,
    ERROR_GPU_RELEASE_FAILED,
    ERROR_GPU_UNAVAILABLE,
    ERROR_MISSING_BLOB,
    file_sha256,
    validate_artifact_name,
    validate_sha256,
    validate_task_id,
)
from minimax.gpu_coordinator import GpuBusyError, GpuReleaseError, GpuUnavailableError


class MissingBlobError(RuntimeError):
    """Raised when the remote GPU Agent reports a missing input blob."""


class RemoteProgress:
    """Drop-in replacement for ComfyProgress backed by GPU Agent WS + poll snapshots."""

    ACTIVE = {"submitting", "queued", "running", "unknown"}

    def __init__(self, url: str, token: str, *, max_jobs: int = 128):
        parts = urlsplit(url.rstrip("/"))
        self.url = urlunsplit(
            (
                "wss" if parts.scheme == "https" else "ws",
                parts.netloc,
                parts.path.rstrip("/") + "/v1/ws",
                "",
                "",
            )
        )
        self.token = token
        self.max_jobs = max_jobs
        self.lock = threading.Lock()
        self.connected = False
        self.entries: OrderedDict[str, dict] = OrderedDict()

    def set_connected(self, connected: bool) -> None:
        with self.lock:
            self.connected = connected

    def discard(self, job_id: str) -> None:
        with self.lock:
            self.entries.pop(job_id, None)

    def update(self, task_id: str, progress: dict | None) -> None:
        if not isinstance(task_id, str) or not isinstance(progress, dict):
            return
        with self.lock:
            self.entries[task_id] = dict(progress)
            self.entries.move_to_end(task_id)
            while len(self.entries) > self.max_jobs:
                self.entries.popitem(last=False)

    def snapshot(self, job: dict) -> dict | None:
        if job.get("workflow") == "live_avatar":
            return None
        if job["status"] not in self.ACTIVE or job.get("hidden"):
            return None
        job_id = job["id"]
        if job["workflow"] == "long_video" or (
            job["workflow"] in {"video_head_swap", "video_motion_transfer"} and job.get("segments")
        ):
            try:
                job_id = job["segments"][job["current_index"]]["backend_id"]
            except (KeyError, IndexError, TypeError):
                return None
        with self.lock:
            entry = self.entries.get(job_id)
            if entry is None:
                return {
                    "phase": "waiting",
                    "value": None,
                    "max": None,
                    "updated_at": None,
                    "connection": "reconnecting" if not self.connected else "syncing",
                }
            return {
                "phase": entry.get("phase", "waiting"),
                "value": entry.get("value"),
                "max": entry.get("max"),
                "updated_at": entry.get("updated_at"),
                "connection": entry.get("connection") if self.connected else "reconnecting",
            }

    async def run(self, *, retry_delay: float = 1.0) -> None:
        delay = retry_delay
        headers = {"Authorization": f"Bearer {self.token}"}
        try:
            while True:
                try:
                    async with connect(
                        self.url,
                        additional_headers=headers,
                        proxy=None,
                        open_timeout=5,
                        close_timeout=1,
                        max_size=1024 * 1024,
                        max_queue=16,
                    ) as websocket:
                        self.set_connected(True)
                        delay = retry_delay
                        async for message in websocket:
                            if not isinstance(message, str):
                                continue
                            with suppress(ValueError, TypeError):
                                payload = json.loads(message)
                                if payload.get("type") == "progress":
                                    self.update(payload.get("task_id", ""), payload.get("progress"))
                except (OSError, WebSocketException, TimeoutError) as exc:
                    logging.debug("GPU Agent 进度连接不可用：%s", exc)
                finally:
                    self.set_connected(False)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        finally:
            self.set_connected(False)


class RemoteGpuProxy:
    """Drop-in replacement for GpuCoordinator when GPU resources live on a remote Agent."""

    def __init__(self, client: "GpuAgentClient", *, idle_seconds: float = 300.0):
        self.client = client
        self.idle_seconds = idle_seconds
        self._lock = threading.RLock()

    @contextmanager
    def operation(self, _action: str):
        if not self._lock.acquire(blocking=False):
            raise GpuBusyError("GPU正在协调提交或释放，请稍后重试")
        try:
            yield
        finally:
            self._lock.release()

    def prepare(self, _runtimes) -> None:
        # Actual cross-runtime admission and cache eviction run atomically on the Agent.
        return None

    def used(self, _runtimes) -> None:
        return None

    def fail(self, _runtime: str, _error) -> None:
        return None

    def tick(self) -> None:
        # Idle cache release is owned by the remote Agent next to the GPU.
        return None

    def snapshot(self) -> dict:
        try:
            return self.client.gpu_snapshot()
        except (httpx.HTTPError, OSError, ValueError):
            return {
                "state": "unknown",
                "generation": 0,
                "observed_at": 0,
                "idle_seconds": self.idle_seconds,
                "label": self.client.label,
                "backends": [
                    {
                        "runtime": "agent",
                        "state": "unknown",
                        "owner": self.client.label,
                        "error": "算力节点暂不可达，请确认 HomePC GPU Agent 已启动",
                    }
                ],
                "last_release": None,
            }

    def release(self) -> dict:
        with self.operation("release"):
            return self.client.gpu_release()


def _iter_file(path: Path, chunk_size: int = 1024 * 1024):
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            yield chunk


class GpuAgentClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        label: str = "HomePC RTX 4090",
        transport=None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.label = label
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=self._headers,
            trust_env=False,
            transport=transport,
            timeout=httpx.Timeout(10.0, read=60.0, write=60.0),
        )

    def close(self) -> None:
        self._client.close()

    def _raise_for_response(self, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        detail = f"算力节点请求失败（{response.status_code}）"
        error_type = None
        with suppress(ValueError, AttributeError):
            body = response.json()
            if isinstance(body, dict):
                if isinstance(body.get("detail"), str):
                    detail = body["detail"]
                error_type = body.get("error_type")
        if response.status_code == 409:
            if error_type == ERROR_GPU_BUSY:
                raise GpuBusyError(detail)
            if error_type == ERROR_GPU_UNAVAILABLE:
                raise GpuUnavailableError(detail)
            if error_type == ERROR_GPU_RELEASE_FAILED:
                raise GpuReleaseError(detail)
            if error_type == ERROR_MISSING_BLOB:
                raise MissingBlobError(detail)
            raise ValueError(detail)
        if response.status_code in {400, 422}:
            from minimax.mobile_service import MobileRejected

            raise MobileRejected(detail)
        response.raise_for_status()

    def health(self) -> dict:
        response = self._client.get("/v1/health", timeout=5.0)
        self._raise_for_response(response)
        data = response.json()
        if isinstance(data, dict) and isinstance(data.get("label"), str) and data["label"]:
            self.label = data["label"]
        return data

    def capabilities(self) -> dict:
        response = self._client.get("/v1/capabilities", timeout=10.0)
        self._raise_for_response(response)
        data = response.json()
        if isinstance(data, dict) and isinstance(data.get("label"), str) and data["label"]:
            self.label = data["label"]
        return data

    def gpu_snapshot(self) -> dict:
        response = self._client.get("/v1/gpu", timeout=5.0)
        self._raise_for_response(response)
        return response.json()

    def gpu_release(self) -> dict:
        response = self._client.post("/v1/gpu/release", timeout=30.0)
        self._raise_for_response(response)
        return response.json()

    def queue_status(self) -> dict:
        response = self._client.get("/v1/queue", timeout=5.0)
        self._raise_for_response(response)
        return response.json()

    def ensure_blob(self, path: Path) -> str:
        digest = file_sha256(path)
        head = self._client.head(f"/v1/blobs/{digest}", timeout=10.0)
        if head.status_code == 200:
            return digest
        if head.status_code != 404:
            self._raise_for_response(head)
        put = self._client.put(
            f"/v1/blobs/{digest}",
            content=_iter_file(path),
            headers={"Content-Type": "application/octet-stream"},
            timeout=httpx.Timeout(10.0, read=60.0, write=300.0),
        )
        self._raise_for_response(put)
        return digest

    def submit_job(self, payload: dict) -> dict:
        response = self._client.post(
            "/v1/jobs",
            json=payload,
            timeout=httpx.Timeout(10.0, read=180.0, write=30.0),
        )
        self._raise_for_response(response)
        return response.json()

    def get_job(self, task_id: str) -> dict:
        canonical = validate_task_id(task_id)
        response = self._client.get(f"/v1/jobs/{canonical}", timeout=15.0)
        self._raise_for_response(response)
        return response.json()

    def download_artifact(
        self, task_id: str, name: str, expected_sha256: str, destination: Path
    ) -> Path:
        canonical = validate_task_id(task_id)
        safe_name = validate_artifact_name(name)
        digest = validate_sha256(expected_sha256)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary: Path | None = None
        hasher = hashlib.sha256()
        try:
            fd, temp_name = tempfile.mkstemp(prefix=".download-", dir=destination.parent)
            temporary = Path(temp_name)
            with (
                os.fdopen(fd, "wb") as stream,
                self._client.stream(
                    "GET",
                    f"/v1/jobs/{canonical}/artifacts/{safe_name}",
                    timeout=httpx.Timeout(10.0, read=300.0, write=30.0),
                ) as response,
            ):
                self._raise_for_response(response)
                for chunk in response.iter_bytes(1024 * 1024):
                    if chunk:
                        hasher.update(chunk)
                        stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            if hasher.hexdigest() != digest:
                raise ValueError(f"下载产物 SHA256 校验失败：{safe_name}")
            os.replace(temporary, destination)
            temporary = None
            return destination
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def delete_job(self, task_id: str) -> dict:
        canonical = validate_task_id(task_id)
        response = self._client.delete(f"/v1/jobs/{canonical}", timeout=15.0)
        self._raise_for_response(response)
        return response.json()

    def transcribe(self, path: Path) -> dict:
        digest = self.ensure_blob(path)
        response = self._client.post(
            "/v1/transcribe",
            json={"sha256": digest, "filename": path.name},
            timeout=httpx.Timeout(10.0, read=240.0, write=30.0),
        )
        self._raise_for_response(response)
        return response.json()

    def assemble_segmented(
        self,
        task_id: str,
        *,
        segments: list[dict],
        source_sha256: str,
        source_name: str = "source.mp4",
        video_frames: int,
        has_audio: bool,
    ) -> dict:
        canonical = validate_task_id(task_id)
        response = self._client.post(
            "/v1/media/assemble",
            json={
                "task_id": canonical,
                "source_sha256": validate_sha256(source_sha256),
                "source_name": source_name,
                "video_frames": video_frames,
                "has_audio": has_audio,
                "segments": segments,
            },
            timeout=httpx.Timeout(10.0, read=300.0, write=30.0),
        )
        self._raise_for_response(response)
        return response.json()
