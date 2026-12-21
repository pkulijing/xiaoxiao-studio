"""Shared protocol, validation helpers, and error constants for remote GPU execution."""

import hashlib
import re
from pathlib import Path
from typing import Protocol
from uuid import UUID

ERROR_GPU_BUSY = "gpu_busy"
ERROR_GPU_UNAVAILABLE = "gpu_unavailable"
ERROR_GPU_RELEASE_FAILED = "gpu_release_failed"
ERROR_MISSING_BLOB = "missing_blob"
ERROR_REJECTED = "rejected"

AGENT_WORKFLOWS = frozenset(
    {
        "moss",
        "h3_image",
        "z_image",
        "sensenova",
        "qwen",
        "i2i",
        "i2v",
        "video_head_swap",
        "video_motion_transfer",
        "tts",
        "voice_convert",
        "music",
        "lip_sync_h3",
        "lip_sync_soulx",
        "long_video_segment",
        "video_head_swap_segment",
        "video_motion_transfer_segment",
    }
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ARTIFACT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")


def validate_task_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("任务ID格式无效")
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("任务ID格式无效") from exc
    if canonical != value:
        raise ValueError("任务ID格式无效")
    return canonical


def validate_sha256(value: object) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError("Blob SHA256 格式无效")
    return value


def validate_artifact_name(value: object) -> str:
    if (
        not isinstance(value, str)
        or not _ARTIFACT_RE.fullmatch(value)
        or value in {".", ".."}
        or Path(value).name != value
    ):
        raise ValueError("产物文件名无效")
    return value


def file_sha256(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class ComputeBackend(Protocol):
    """Minimal contract between the NAS control plane and a compute worker."""

    def health(self) -> dict: ...

    def capabilities(self) -> dict: ...

    def gpu_snapshot(self) -> dict: ...

    def gpu_release(self) -> dict: ...

    def queue_status(self) -> dict: ...

    def ensure_blob(self, path: Path) -> str: ...

    def submit_job(self, payload: dict) -> dict: ...

    def get_job(self, task_id: str) -> dict: ...

    def download_artifact(
        self, task_id: str, name: str, expected_sha256: str, destination: Path
    ) -> Path: ...

    def delete_job(self, task_id: str) -> dict: ...

    def transcribe(self, path: Path) -> dict: ...

    def assemble_segmented(
        self,
        task_id: str,
        *,
        segments: list[dict],
        source_sha256: str,
        source_name: str = "source.mp4",
        video_frames: int,
        has_audio: bool,
    ) -> dict: ...

    def close(self) -> None: ...
