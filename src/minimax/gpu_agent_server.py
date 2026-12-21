"""HomePC GPU Agent: token-authenticated compute node over ComfyUI, SoulX, and ASR."""

import argparse
import asyncio
import fcntl
import hmac
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from minimax.audio_media import AudioMedia
from minimax.audio_transcriber import AudioTranscriber
from minimax.audio_workflow import audio_models as local_audio_models
from minimax.comfy_progress import ComfyProgress
from minimax.gpu_agent_protocol import (
    AGENT_WORKFLOWS,
    ERROR_GPU_BUSY,
    ERROR_GPU_RELEASE_FAILED,
    ERROR_GPU_UNAVAILABLE,
    ERROR_MISSING_BLOB,
    ERROR_REJECTED,
    file_sha256,
    validate_artifact_name,
    validate_sha256,
    validate_task_id,
)
from minimax.gpu_agent_store import MAX_BLOB_BYTES, TERMINAL_STATUSES, GpuAgentStore
from minimax.gpu_backends import ComfyGpuBackend, WorkerGpuBackend
from minimax.gpu_coordinator import (
    GpuBusyError,
    GpuCoordinator,
    GpuReleaseError,
    GpuUnavailableError,
)
from minimax.h3_talking_media import H3TalkingMedia
from minimax.h3_talking_workflow import H3_TALKING_MAX_SECONDS, H3TalkingWorkflow
from minimax.head_swap_media import HeadSwapMedia
from minimax.lip_sync import LipSyncRunner
from minimax.lip_sync_models import lip_sync_models as local_lip_sync_models
from minimax.mobile_service import MobileGateway, MobileRejected
from minimax.mobile_workflows import MobileWorkflows
from minimax.motion_transfer_media import MotionTransferMedia
from minimax.music_workflow import music_capabilities as local_music_capabilities
from minimax.repo_paths import main_checkout
from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia
from minimax.segmented_motion_transfer_media import SegmentedMotionTransferMedia
from minimax.video_models import execution_metrics
from minimax.video_models import video_capabilities as local_video_capabilities
from minimax.wan_animate_workflow import wan_animate_capabilities as local_motion_capabilities

ACTIVE_STATUSES = frozenset({"submitting", "queued", "running", "unknown"})
_SEGMENTED_WORKFLOWS = frozenset(
    {"long_video_segment", "video_head_swap_segment", "video_motion_transfer_segment"}
)


class AgentError(Exception):
    def __init__(self, status_code: int, error_type: str, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.error_type = error_type
        self.detail = detail


@dataclass
class GpuAgentConfig:
    repo_root: Path
    main_root: Path
    comfy_dir: Path
    state_dir: Path
    token: str
    comfy_url: str = "http://127.0.0.1:8188"
    agent_id: str = "homepc-4090"
    label: str = "HomePC RTX 4090"
    host: str = "127.0.0.1"
    port: int = 8190
    blob_max_bytes: int = 10 * 1024**3
    idle_seconds: float = 300.0
    ttl_seconds: float = 86400.0
    clock = time.time
    monotonic = time.monotonic


class _SoulxController:
    """Adapter exposing thread/busy/_runner fields expected by WorkerGpuBackend."""

    def __init__(self, main_root: Path):
        self.main_root = main_root
        self._runner: LipSyncRunner | None = None
        self.thread: threading.Thread | None = None
        self.cleanup_error: str | None = None

    @property
    def runner(self) -> LipSyncRunner:
        if self._runner is None:
            app = self.main_root / "third_party/SoulX-FlashHead"
            self._runner = LipSyncRunner(app, app / ".venv/bin/python")
        return self._runner

    def release(self) -> None:
        if self._runner is not None:
            self._runner.release()

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()
        if self.thread is not None:
            self.thread.join(timeout=10)


def _media_type_for(name: str) -> str:
    return {
        ".mp4": "video/mp4",
        ".png": "image/png",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".mp3": "audio/mpeg",
    }.get(Path(name).suffix.lower(), "application/octet-stream")


def _safe_suffix(name: str, allowed: set[str], fallback: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in allowed:
        return suffix
    return fallback


class GpuAgentService:
    def __init__(
        self,
        config: GpuAgentConfig,
        *,
        gateway=None,
        soulx_runner: LipSyncRunner | None = None,
        transcriber: AudioTranscriber | None = None,
    ):
        self.config = config
        self.gateway = gateway or MobileGateway(config.comfy_url)
        self.lock = threading.RLock()
        self.sending: set[str] = set()
        self.store = GpuAgentStore(
            config.state_dir,
            config.comfy_dir,
            blob_max_bytes=config.blob_max_bytes,
            clock=config.clock,
        )
        self.workflows = MobileWorkflows(config.repo_root)
        self.progress = ComfyProgress(config.comfy_url, clock=config.clock)
        self.transcriber = transcriber or AudioTranscriber(config.repo_root)
        self._soulx = _SoulxController(config.main_root)
        if soulx_runner is not None:
            self._soulx._runner = soulx_runner
        self._closed = False
        self.gpu = GpuCoordinator(
            {
                "comfy": ComfyGpuBackend(
                    self.gateway,
                    active=self._comfy_active,
                    exclusive=self._comfy_exclusive,
                    clock=config.monotonic,
                ),
                "soulx": WorkerGpuBackend(
                    lambda: self._soulx,
                    owner="SoulX对口型",
                    release=self._soulx.release,
                ),
            },
            clock=config.monotonic,
            idle_seconds=config.idle_seconds,
        )
        self._recover_on_startup()

    def _recover_on_startup(self) -> None:
        now = self.config.clock()
        for record in self.store.list_jobs():
            if record.get("status") in ACTIVE_STATUSES and record.get("workflow") in {
                "lip_sync_soulx",
                "assemble_segmented",
            }:
                record.update(
                    status="failed",
                    error="GPU Agent 已重启，本地执行任务中断，请重试",
                    updated_at_epoch=now,
                )
                self.store.save_job(record)

    def close(self) -> None:
        with self.lock:
            self._closed = True
        self._soulx.close()

    def _active_jobs(self) -> list[dict]:
        return [j for j in self.store.list_jobs() if j.get("status") in ACTIVE_STATUSES]

    def _comfy_active(self) -> bool:
        return any(
            j.get("runtime") == "comfy" and j.get("status") in ACTIVE_STATUSES
            for j in self.store.list_jobs()
        )

    def _comfy_exclusive(self) -> bool:
        return any(
            j.get("runtime") == "comfy"
            and j.get("status") in ACTIVE_STATUSES
            and (j.get("workflow") in _SEGMENTED_WORKFLOWS or j.get("workflow") == "lip_sync_h3")
            for j in self.store.list_jobs()
        )

    def _queue_job_ids(self, queue: dict) -> set[str]:
        if not isinstance(queue, dict):
            raise ValueError("队列格式错误")
        ids: set[str] = set()
        for key in ("queue_running", "queue_pending"):
            items = queue.get(key)
            if not isinstance(items, list):
                raise ValueError("队列信息不完整")
            for item in items:
                if (
                    not isinstance(item, list)
                    or len(item) < 2
                    or not isinstance(item[1], str)
                    or not item[1]
                ):
                    raise ValueError("队列条目格式错误")
                ids.add(item[1])
        return ids

    def _public_job(self, record: dict) -> dict:
        result = {
            key: value
            for key, value in record.items()
            if key not in {"graph", "pinned_blobs", "prepared_files", "h3_geometry", "h3_audio"}
        }
        if record.get("runtime") == "comfy" and record.get("status") in ACTIVE_STATUSES:
            snapshot = self.progress.snapshot(
                {
                    "id": record["task_id"],
                    "workflow": record.get("workflow"),
                    "lip_sync_model": "h3" if record.get("workflow") == "lip_sync_h3" else None,
                    "status": record["status"],
                    "hidden": False,
                    "graph": record.get("graph") or {},
                }
            )
            if snapshot is not None:
                result["progress"] = snapshot
        return result

    def health(self) -> dict:
        try:
            self.gateway.request("GET", "/system_stats")
            comfy_available = True
            message = f"{self.config.label} 已连接"
        except (ValueError, OSError, httpx.HTTPError):
            comfy_available = False
            message = f"{self.config.label} 的 ComfyUI 暂不可用"
        return {
            "agent_id": self.config.agent_id,
            "label": self.config.label,
            "comfy_available": comfy_available,
            "message": message,
            "realtime_available": False,
        }

    def capabilities(self) -> dict:
        try:
            object_info = self.gateway.request("GET", "/object_info")
        except (ValueError, OSError, httpx.HTTPError):
            object_info = None
        if isinstance(object_info, dict):
            music = local_music_capabilities(lambda: object_info)
            video = local_video_capabilities(object_info)
            motion = local_motion_capabilities(object_info)
        else:
            music = {
                "model": "ACE-Step 1.5 XL-SFT",
                "precision": "BF16",
                "available": False,
                "reason": "无法连接算力节点的音乐生成后端，请稍后重试",
                "models": [],
            }
            video = local_video_capabilities({})
            for row in video["models"]:
                row.update(available=False, reason="无法连接算力节点的视频生成后端，请稍后重试")
            motion = local_motion_capabilities({})
        return {
            "agent_id": self.config.agent_id,
            "label": self.config.label,
            "audio": local_audio_models(self.config.repo_root),
            "music": music,
            "video": video,
            "motion_transfer": motion,
            "lip_sync": local_lip_sync_models(self.config.main_root, self.gateway),
            "transcribe_available": self._transcribe_ready(),
        }

    def _transcribe_ready(self) -> bool:
        root = self.config.main_root
        return (
            (root / "third_party/MeanVC2/.venv/bin/python").is_file()
            and (self.config.repo_root / "scripts/audio_transcribe_worker.py").is_file()
            and (root / "models/audio/asr/whisper-base").is_dir()
        )

    def gpu_snapshot(self) -> dict:
        snap = self.gpu.snapshot()
        snap["agent_id"] = self.config.agent_id
        snap["label"] = self.config.label
        return snap

    def gpu_release(self) -> dict:
        try:
            snap = self.gpu.release()
        except GpuReleaseError as exc:
            raise AgentError(409, ERROR_GPU_RELEASE_FAILED, str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise AgentError(409, ERROR_GPU_BUSY, str(exc)) from exc
        snap["agent_id"] = self.config.agent_id
        snap["label"] = self.config.label
        return snap

    def queue_status(self) -> dict:
        try:
            queue = self.gateway.request("GET", "/queue")
            ids = self._queue_job_ids(queue)
        except (ValueError, OSError, httpx.HTTPError) as exc:
            raise AgentError(503, ERROR_GPU_UNAVAILABLE, f"无法核对 ComfyUI 队列：{exc}") from exc
        return {
            "queue_running": len(queue["queue_running"]),
            "queue_pending": len(queue["queue_pending"]),
            "job_ids": sorted(ids),
            "active_agent_jobs": len(self._active_jobs()),
        }

    def _stage_input(
        self, task_id: str, inputs: dict, key: str, allowed_suffixes: set[str], fallback: str
    ) -> tuple[str, Path, dict]:
        meta = inputs.get(key)
        if not isinstance(meta, dict):
            raise AgentError(400, ERROR_REJECTED, f"缺少输入素材：{key}")
        sha = validate_sha256(meta.get("sha256"))
        if not self.store.has_blob(sha):
            raise AgentError(409, ERROR_MISSING_BLOB, f"缺少输入 Blob：{sha}")
        suffix = _safe_suffix(str(meta.get("filename", fallback)), allowed_suffixes, fallback)
        local_name = f"in_{key}{suffix}"
        path = self.store.stage_blob(task_id, sha, local_name)
        return f"minimax-agent/{task_id}/{local_name}", path, meta

    def _size_from(self, meta: dict, path: Path) -> tuple[int, int]:
        w, h = meta.get("width"), meta.get("height")
        if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
            return (w, h)
        with Image.open(path) as img:
            return img.size

    def _translate_gpu_error(self, exc: Exception) -> AgentError:
        if isinstance(exc, GpuBusyError):
            return AgentError(409, ERROR_GPU_BUSY, str(exc))
        if isinstance(exc, GpuReleaseError):
            return AgentError(409, ERROR_GPU_RELEASE_FAILED, str(exc))
        if isinstance(exc, GpuUnavailableError):
            return AgentError(409, ERROR_GPU_UNAVAILABLE, str(exc))
        return AgentError(400, ERROR_REJECTED, str(exc))

    def submit_job(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise AgentError(400, ERROR_REJECTED, "任务请求体无效")
        task_id = validate_task_id(payload.get("task_id"))
        workflow = payload.get("workflow")
        if not isinstance(workflow, str) or workflow not in AGENT_WORKFLOWS:
            raise AgentError(400, ERROR_REJECTED, f"不支持的工作流：{workflow}")
        params = payload.get("params") or {}
        inputs = payload.get("inputs") or {}
        if not isinstance(params, dict) or not isinstance(inputs, dict):
            raise AgentError(400, ERROR_REJECTED, "params 与 inputs 必须是对象")

        with self.lock, suppress(KeyError):
            return self._public_job(self.store.load_job(task_id))

        runtime = "soulx" if workflow == "lip_sync_soulx" else "comfy"
        pinned = []
        for meta in inputs.values():
            if isinstance(meta, dict) and meta.get("sha256"):
                sha = validate_sha256(meta["sha256"])
                if not self.store.has_blob(sha):
                    raise AgentError(409, ERROR_MISSING_BLOB, f"缺少输入 Blob：{sha}")
                pinned.append(sha)

        try:
            with self.gpu.operation("submit"):
                with self.lock:
                    with suppress(KeyError):
                        return self._public_job(self.store.load_job(task_id))
                    if self._closed:
                        raise GpuUnavailableError("GPU Agent 正在关闭")
                    if runtime == "soulx" and self._active_jobs():
                        raise GpuBusyError("已有生成任务，请完成或核对状态后再运行对口型")
                    if workflow in _SEGMENTED_WORKFLOWS | {"lip_sync_h3"}:
                        if self._active_jobs():
                            raise GpuBusyError("已有生成任务，请等待完成或核对状态")
                        queue = self.gateway.request("GET", "/queue")
                        if self._queue_job_ids(queue):
                            raise GpuBusyError("ComfyUI 已有任务，请等待完成")
                self.gpu.prepare({runtime})
                self.store.pin(task_id, pinned)
                if workflow == "lip_sync_soulx":
                    return self._submit_soulx(task_id, params, inputs, pinned)
                return self._submit_comfy(task_id, workflow, params, inputs, pinned)
        except AgentError:
            self.store.unpin(task_id)
            raise
        except (GpuBusyError, GpuUnavailableError, GpuReleaseError) as exc:
            self.store.unpin(task_id)
            raise self._translate_gpu_error(exc) from exc
        except MobileRejected as exc:
            self.store.unpin(task_id)
            raise AgentError(400, ERROR_REJECTED, str(exc)) from exc
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            self.store.unpin(task_id)
            raise AgentError(400, ERROR_REJECTED, str(exc)) from exc

    def _submit_soulx(self, task_id: str, params: dict, inputs: dict, pinned: list[str]) -> dict:
        _, image_path, _ = self._stage_input(
            task_id, inputs, "target", {".png", ".jpg", ".jpeg", ".webp"}, ".png"
        )
        _, audio_path, _ = self._stage_input(
            task_id, inputs, "reference", {".wav", ".mp3", ".flac"}, ".wav"
        )
        now = self.config.clock()
        record = {
            "task_id": task_id,
            "workflow": "lip_sync_soulx",
            "runtime": "soulx",
            "status": "queued",
            "error": None,
            "artifacts": [],
            "metrics": {},
            "pinned_blobs": pinned,
            "created_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "updated_at_epoch": now,
        }
        self.store.save_job(record)
        thread = threading.Thread(
            target=self._run_soulx,
            args=(task_id, image_path, audio_path),
            name=f"agent-soulx-{task_id[:8]}",
            daemon=True,
        )
        self._soulx.thread = thread
        try:
            thread.start()
        except RuntimeError as exc:
            record.update(
                status="failed",
                error=f"无法启动 SoulX：{exc}",
                updated_at_epoch=self.config.clock(),
            )
            self.store.save_job(record)
            self.store.cleanup_job_files(task_id)
            raise
        return self._public_job(record)

    def _run_soulx(self, task_id: str, image_path: Path, audio_path: Path) -> None:
        try:
            with self.lock:
                record = self.store.load_job(task_id)
                record.update(status="running", error=None, updated_at_epoch=self.config.clock())
                self.store.save_job(record)
            with tempfile.TemporaryDirectory(prefix="agent-soulx-") as temp:
                result = self._soulx.runner.run(image_path, audio_path, Path(temp) / "result")
                out_dir = self.store.output_dir(task_id)
                out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                dest = out_dir / "result_00001.mp4"
                shutil.copyfile(result, dest)
                artifact = {
                    "name": dest.name,
                    "role": "output",
                    "sha256": file_sha256(dest),
                    "size": dest.stat().st_size,
                    "media_type": "video/mp4",
                }
            with self.lock:
                record = self.store.load_job(task_id)
                record.update(
                    status="completed",
                    error=None,
                    artifacts=[artifact],
                    updated_at_epoch=self.config.clock(),
                )
                self.store.save_job(record)
        except Exception as exc:
            with self.lock, suppress(KeyError):
                record = self.store.load_job(task_id)
                record.update(
                    status="failed",
                    error=f"对口型失败：{exc}",
                    updated_at_epoch=self.config.clock(),
                )
                self.store.save_job(record)
        finally:
            with self.lock:
                input_dir = self.store.input_dir(task_id)
                if input_dir.exists():
                    shutil.rmtree(input_dir, ignore_errors=True)

    def _submit_comfy(
        self, task_id: str, workflow: str, params: dict, inputs: dict, pinned: list[str]
    ) -> dict:
        now = self.config.clock()
        prefix = f"minimax-agent/{task_id}/result"
        metrics: dict = {}
        extra_record: dict = {}
        image_exts = {".png", ".jpg", ".jpeg", ".webp"}
        audio_exts = {".wav", ".mp3", ".flac"}
        video_exts = {".mp4"}

        if workflow == "lip_sync_h3":
            _, image_path, _ = self._stage_input(task_id, inputs, "target", image_exts, ".png")
            _, audio_path, _ = self._stage_input(task_id, inputs, "reference", audio_exts, ".wav")
            in_dir = self.store.input_dir(task_id)
            in_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            prepared_image = in_dir / "h3-image.png"
            prepared_audio = in_dir / "h3-audio.wav"
            with Image.open(image_path) as img:
                transposed = ImageOps.exif_transpose(img)
                geometry = H3TalkingMedia.geometry(*transposed.size)
                geometry.prepare(transposed).save(prepared_image)
            audio_info = AudioMedia.prepare(
                audio_path, prepared_audio, max_duration=H3_TALKING_MAX_SECONDS
            )
            prompt = str(params.get("prompt", "")).strip()
            seed = int(params.get("seed", 0))
            graph = H3TalkingWorkflow(
                image=f"minimax-agent/{task_id}/h3-image.png",
                audio=f"minimax-agent/{task_id}/h3-audio.wav",
                prompt=H3TalkingWorkflow.prompt
                + (" Performance direction: " + prompt if prompt else ""),
                seed=seed,
                seconds=audio_info.duration,
                width=geometry.canvas_size[0],
                height=geometry.canvas_size[1],
                filename_prefix=f"minimax-agent/{task_id}/h3_raw",
            ).build()
            extra_record["h3_geometry"] = {
                "source_size": list(geometry.source_size),
                "output_size": list(geometry.output_size),
                "canvas_size": list(geometry.canvas_size),
                "crop_box": list(geometry.crop_box),
                "seconds": audio_info.duration,
            }
            extra_record["h3_audio"] = str(prepared_audio)
            metrics["seconds"] = audio_info.duration
        elif workflow in {"video_head_swap", "video_motion_transfer"}:
            _, video_path, _ = self._stage_input(task_id, inputs, "target", video_exts, ".mp4")
            ref_rel, _, _ = self._stage_input(task_id, inputs, "reference", image_exts, ".png")
            prepared = self.store.input_dir(task_id) / "prepared.mp4"
            prepared.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            prepared.unlink(missing_ok=True)
            if workflow == "video_motion_transfer":
                info = MotionTransferMedia.prepare(video_path, prepared)
            else:
                info = HeadSwapMedia.prepare(video_path, prepared)
            metrics.update(
                seconds=info.duration,
                video_frames=info.frame_count,
                video_has_audio=info.has_audio,
            )
            graph = self.workflows.build(
                workflow,
                prompt=str(params.get("prompt", "")),
                seed=int(params.get("seed", 42)),
                target=f"minimax-agent/{task_id}/prepared.mp4",
                reference=ref_rel,
                video_info=info,
                prefix=prefix,
            )
        elif workflow in {"video_head_swap_segment", "video_motion_transfer_segment"}:
            _, video_path, _ = self._stage_input(task_id, inputs, "target", video_exts, ".mp4")
            ref_rel, _, _ = self._stage_input(task_id, inputs, "reference", image_exts, ".png")
            segment = params.get("segment")
            if not isinstance(segment, dict):
                raise ValueError("缺少分段参数")
            continue_rel = None
            tail_prefix = None
            if workflow == "video_motion_transfer_segment":
                if "continue_motion" in inputs:
                    continue_rel, _, _ = self._stage_input(
                        task_id, inputs, "continue_motion", image_exts, ".png"
                    )
                if not params.get("is_last", False):
                    tail_prefix = f"minimax-agent/{task_id}/tail"
            prepared = self.store.input_dir(task_id) / "prepared.mp4"
            prepared.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            prepared.unlink(missing_ok=True)
            base_workflow = (
                "video_motion_transfer"
                if workflow == "video_motion_transfer_segment"
                else "video_head_swap"
            )
            if workflow == "video_motion_transfer_segment":
                info = SegmentedMotionTransferMedia.prepare(video_path, prepared, segment)
            else:
                info = SegmentedHeadSwapMedia.prepare(video_path, prepared, segment)
            metrics.update(
                output_size=[info.width, info.height],
                video_frames=info.frame_count,
                video_has_audio=info.has_audio,
                seconds=info.duration,
            )
            graph = self.workflows.build(
                base_workflow,
                prompt=str(params.get("prompt", "")),
                seed=int(params.get("seed", 42)),
                target=f"minimax-agent/{task_id}/prepared.mp4",
                reference=ref_rel,
                video_info=info,
                continue_motion=continue_rel,
                tail_prefix=tail_prefix,
                prefix=prefix,
            )
        elif workflow == "long_video_segment":
            target_rel, target_path, target_meta = self._stage_input(
                task_id, inputs, "target", image_exts, ".png"
            )
            source_size = params.get("source_size")
            if (
                not isinstance(source_size, list)
                or len(source_size) != 2
                or any(type(v) is not int or v <= 0 for v in source_size)
            ):
                source_size = list(self._size_from(target_meta, target_path))
            seconds = int(params.get("seconds", 5))
            graph = MobileWorkflows._i2v(
                str(params.get("prompt", "")),
                int(params.get("seed", 42)),
                target_rel,
                tuple(source_size),
                seconds,
                prefix,
                video_model=params.get("video_model", "h3"),
                video_steps=params.get("video_steps"),
            )
            if params.get("continuity") == "reference":
                graph["anchor_end"] = {
                    "class_type": "MiniMaxH3AddGuide",
                    "inputs": {
                        "positive": ["104", 0],
                        "latent": ["104", 1],
                        "vae": ["11", 0],
                        "image": ["resize", 0],
                        "frame_idx": seconds * 24 - 1,
                    },
                }
                graph["16"]["inputs"]["conditioning"] = ["anchor_end", 0]
            graph["tail"] = {
                "class_type": "ImageFromBatch",
                "inputs": {
                    "image": ["trim_frames", 0],
                    "batch_index": seconds * 24 - 1,
                    "length": 1,
                },
            }
            graph["save_tail"] = {
                "class_type": "SaveImage",
                "inputs": {
                    "images": ["tail", 0],
                    "filename_prefix": f"minimax-agent/{task_id}/tail",
                },
            }
        else:
            target_rel = reference_rel = None
            target_size = reference_size = None
            if workflow in {"qwen", "i2i", "i2v"}:
                target_rel, target_path, target_meta = self._stage_input(
                    task_id, inputs, "target", image_exts, ".png"
                )
                target_size = self._size_from(target_meta, target_path)
            if workflow == "qwen" or (workflow == "i2i" and "reference" in inputs):
                reference_rel, ref_path, ref_meta = self._stage_input(
                    task_id, inputs, "reference", image_exts, ".png"
                )
                reference_size = self._size_from(ref_meta, ref_path)
            if workflow == "voice_convert":
                target_rel, _, _ = self._stage_input(task_id, inputs, "target", audio_exts, ".wav")
                reference_rel, _, _ = self._stage_input(
                    task_id, inputs, "reference", audio_exts, ".wav"
                )
            elif workflow == "tts" and "reference" in inputs:
                reference_rel, _, _ = self._stage_input(
                    task_id, inputs, "reference", audio_exts, ".wav"
                )
            build_kwargs = {
                key: value
                for key, value in params.items()
                if key
                in {
                    "prompt",
                    "aspect",
                    "seed",
                    "fast",
                    "self_correction",
                    "edit_model",
                    "edit_task",
                    "seconds",
                    "video_model",
                    "video_steps",
                    "audio_model",
                    "language",
                    "voice",
                    "instruct",
                    "reference_text",
                    "conversion_mode",
                    "music_mode",
                    "music_engine",
                    "music_seconds",
                    "lyrics",
                    "bpm",
                    "music_language",
                    "music_key",
                    "music_timesignature",
                }
            }
            graph = self.workflows.build(
                workflow,
                target=target_rel,
                reference=reference_rel,
                target_size=target_size,
                reference_size=reference_size,
                prefix=prefix,
                **build_kwargs,
            )

        record = {
            "task_id": task_id,
            "workflow": workflow,
            "runtime": "comfy",
            "status": "submitting",
            "error": None,
            "artifacts": [],
            "metrics": metrics,
            "graph": graph,
            "pinned_blobs": pinned,
            "created_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "updated_at_epoch": now,
            **extra_record,
        }
        with self.lock:
            self.store.save_job(record)
            self.sending.add(task_id)
        try:
            response = self.gateway.request(
                "POST", "/prompt", {"prompt_id": task_id, "prompt": graph}
            )
            if (
                response.get("prompt_id") != task_id
                or response.get("error")
                or response.get("node_errors")
            ):
                raise MobileRejected("ComfyUI 未确认任务 ID 或返回节点错误")
            status, error = "queued", None
        except MobileRejected as exc:
            status, error = "failed", str(exc)
            self.store.cleanup_job_files(task_id)
        except (httpx.HTTPError, OSError, ValueError):
            status, error = "unknown", "提交结果暂不明确，正在核对原任务；请勿重复提交"
        with self.lock:
            self.sending.discard(task_id)
            record = self.store.load_job(task_id)
            if record["status"] in {"submitting", "unknown"}:
                record.update(
                    status=status,
                    error=error,
                    updated_at_epoch=self.config.clock(),
                )
                self.store.save_job(record)
            return self._public_job(record)

    def _collect_comfy_artifacts(self, record: dict, history_record: dict) -> list[dict]:
        task_id = record["task_id"]
        expected_subfolder = f"minimax-agent/{task_id}"
        outputs = history_record.get("outputs", {})
        workflow = record["workflow"]
        if workflow == "lip_sync_h3":
            items = outputs.get("92", {}).get("images", [])
            if len(items) != 1:
                raise ValueError("H3 完成但没有唯一可读取的原始视频")
            item = items[0]
            name = item.get("filename", "")
            if (
                item.get("type") != "output"
                or item.get("subfolder") != expected_subfolder
                or Path(name).name != name
                or not name.startswith("h3_raw_")
                or not name.endswith(".mp4")
            ):
                raise ValueError("H3 结果不属于该任务的专用目录")
            out_dir = self.store.output_dir(task_id)
            raw = self.store.artifact_path(task_id, name)
            dest = out_dir / "result_00001.mp4"
            if not dest.exists():
                geom_data = record["h3_geometry"]
                from minimax.lip_sync_geometry import LipSyncGeometry

                geometry = LipSyncGeometry(
                    tuple(geom_data["source_size"]),
                    tuple(geom_data["output_size"]),
                    tuple(geom_data["canvas_size"]),
                    tuple(geom_data["crop_box"]),
                )
                audio_path = Path(record["h3_audio"])
                with tempfile.TemporaryDirectory(prefix="agent-h3-", dir=out_dir) as tmp:
                    staged = Path(tmp) / "video.mp4"
                    H3TalkingMedia.finish(raw, audio_path, staged, geometry, geom_data["seconds"])
                    staged.replace(dest)
            raw.unlink(missing_ok=True)
            return [
                {
                    "name": dest.name,
                    "role": "output",
                    "sha256": file_sha256(dest),
                    "size": dest.stat().st_size,
                    "media_type": "video/mp4",
                }
            ]

        if workflow in {"video_head_swap", "video_motion_transfer", "video_head_swap_segment"}:
            selected = [("92", "images", "output")]
        elif workflow in {"long_video_segment", "video_motion_transfer_segment"}:
            selected = [("92", "images", "output"), ("save_tail", "images", "tail")]
        else:
            selected = None

        artifacts: list[dict] = []
        seen: set[str] = set()

        def add_item(item: dict, role: str) -> None:
            if item.get("type") != "output" or item.get("subfolder") != expected_subfolder:
                raise ValueError("结果不属于该任务的专用目录")
            name = validate_artifact_name(item.get("filename"))
            if name in seen:
                return
            path = self.store.artifact_path(task_id, name)
            seen.add(name)
            artifacts.append(
                {
                    "name": name,
                    "role": role,
                    "sha256": file_sha256(path),
                    "size": path.stat().st_size,
                    "media_type": _media_type_for(name),
                }
            )

        if selected is not None:
            for node_id, key, role in selected:
                node_out = outputs.get(node_id)
                if not node_out:
                    continue
                for item in node_out.get(key, []):
                    add_item(item, role)
        else:
            for node_out in outputs.values():
                for item in node_out.get("images", []) + node_out.get("audio", []):
                    add_item(item, "output")

        if not artifacts:
            out_dir = self.store.output_dir(task_id)
            for path in sorted(out_dir.glob("result_*")):
                if path.is_file() and path.name not in seen:
                    seen.add(path.name)
                    artifacts.append(
                        {
                            "name": path.name,
                            "role": "output",
                            "sha256": file_sha256(path),
                            "size": path.stat().st_size,
                            "media_type": _media_type_for(path.name),
                        }
                    )
        return artifacts

    def _poll_comfy(self, record: dict) -> dict:
        task_id = record["task_id"]
        if record["status"] not in ACTIVE_STATUSES or task_id in self.sending:
            return record
        try:
            history = self.gateway.request("GET", f"/history/{task_id}")
            history_record = history.get(task_id) if isinstance(history, dict) else None
            queue = self.gateway.request("GET", "/queue") if not history_record else {}
        except (httpx.HTTPError, OSError, ValueError):
            with self.lock:
                current = self.store.load_job(task_id)
                if current["status"] in ACTIVE_STATUSES:
                    current["error"] = "暂时无法核对 ComfyUI，原任务仍保留"
                    current["updated_at_epoch"] = self.config.clock()
                    self.store.save_job(current)
                return current

        with self.lock:
            current = self.store.load_job(task_id)
            if current["status"] not in ACTIVE_STATUSES:
                return current
            if history_record:
                if current["workflow"] == "i2v":
                    current["metrics"].update(execution_metrics(history_record))
                status = history_record.get("status", {})
                if status.get("status_str") == "error":
                    current.update(
                        status="failed",
                        error="生成失败："
                        + json.dumps(status.get("messages", []), ensure_ascii=False)[-1800:],
                        updated_at_epoch=self.config.clock(),
                    )
                    self._cleanup_inputs(task_id)
                elif status.get("completed"):
                    try:
                        artifacts = self._collect_comfy_artifacts(current, history_record)
                        if not artifacts:
                            raise ValueError("任务完成但没有可读取的结果")
                        current.update(
                            status="completed",
                            error=None,
                            artifacts=artifacts,
                            updated_at_epoch=self.config.clock(),
                        )
                        self._cleanup_inputs(task_id)
                    except (ValueError, OSError, subprocess.SubprocessError) as exc:
                        current.update(
                            status="failed",
                            error=f"生成结果处理失败：{exc}",
                            updated_at_epoch=self.config.clock(),
                        )
            else:
                try:
                    self._queue_job_ids(queue)
                except ValueError:
                    current["error"] = "队列信息不完整，继续保留原任务"
                else:
                    if any(item[1] == task_id for item in queue["queue_running"]):
                        current.update(status="running", error=None)
                    elif any(item[1] == task_id for item in queue["queue_pending"]):
                        current.update(status="queued", error=None)
                    else:
                        current.update(
                            status="unknown",
                            error="服务端暂时查不到任务；可能已重启，未自动重发",
                        )
                current["updated_at_epoch"] = self.config.clock()
            self.store.save_job(current)
            if current["status"] in TERMINAL_STATUSES:
                self.progress.discard(task_id)
            return current

    def _cleanup_inputs(self, task_id: str) -> None:
        folder = self.store.input_dir(task_id)
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)

    def get_job(self, task_id: str) -> dict:
        canonical = validate_task_id(task_id)
        record = self.store.load_job(canonical)
        if record.get("runtime") == "comfy" and record.get("status") in ACTIVE_STATUSES:
            record = self._poll_comfy(record)
        return self._public_job(record)

    def delete_job(self, task_id: str) -> dict:
        canonical = validate_task_id(task_id)
        with self.lock:
            try:
                record = self.store.load_job(canonical)
            except KeyError:
                return {"task_id": canonical, "deleted": False}
            if record.get("status") in ACTIVE_STATUSES:
                raise AgentError(409, ERROR_GPU_BUSY, "任务仍在执行中，不能清理")
            self.progress.discard(canonical)
            existed = self.store.delete_job(canonical)
            return {"task_id": canonical, "deleted": existed}

    def poll_all(self) -> None:
        for record in self._active_jobs():
            if record.get("runtime") == "comfy":
                with suppress(KeyError):
                    self._poll_comfy(record)
        self.store.prune_expired(self.config.ttl_seconds)

    def transcribe(self, sha256: str, filename: str = "reference.wav") -> dict:
        digest = validate_sha256(sha256)
        if not self.store.has_blob(digest):
            raise AgentError(409, ERROR_MISSING_BLOB, f"缺少输入 Blob：{digest}")
        suffix = _safe_suffix(filename, {".wav", ".mp3", ".flac"}, ".wav")
        with tempfile.TemporaryDirectory(prefix="agent-asr-") as folder:
            snapshot = Path(folder) / f"reference{suffix}"
            shutil.copyfile(self.store.blob_path(digest), snapshot)
            AudioMedia.inspect(snapshot, max_duration=90)
            text = self.transcriber.transcribe(snapshot)
            return {"text": text}

    def assemble_segmented(self, payload: dict) -> dict:
        task_id = validate_task_id(payload.get("task_id"))
        with self.lock, suppress(KeyError):
            return self._public_job(self.store.load_job(task_id))
        source_sha = validate_sha256(payload.get("source_sha256"))
        source_name = str(payload.get("source_name") or "source.mp4")
        video_frames = payload.get("video_frames")
        has_audio = payload.get("has_audio")
        segments = payload.get("segments")
        if (
            type(video_frames) is not int
            or video_frames < 1
            or type(has_audio) is not bool
            or not isinstance(segments, list)
            or not segments
        ):
            raise AgentError(400, ERROR_REJECTED, "合成参数无效")
        required = [source_sha]
        for seg in segments:
            if not isinstance(seg, dict):
                raise AgentError(400, ERROR_REJECTED, "分段条目无效")
            required.append(validate_sha256(seg.get("sha256")))
        for digest in required:
            if not self.store.has_blob(digest):
                raise AgentError(409, ERROR_MISSING_BLOB, f"缺少输入 Blob：{digest}")
        self.store.pin(task_id, required)
        now = self.config.clock()
        record = {
            "task_id": task_id,
            "workflow": "assemble_segmented",
            "runtime": "cpu",
            "status": "running",
            "error": None,
            "artifacts": [],
            "metrics": {},
            "pinned_blobs": required,
            "created_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "updated_at_epoch": now,
        }
        self.store.save_job(record)
        try:
            src_suffix = _safe_suffix(source_name, {".mp4"}, ".mp4")
            source_path = self.store.stage_blob(task_id, source_sha, f"source{src_suffix}")
            seg_paths = []
            for idx, seg in enumerate(segments):
                seg_name = _safe_suffix(
                    str(seg.get("filename", f"seg_{idx}.mp4")), {".mp4"}, ".mp4"
                )
                seg_paths.append(
                    self.store.stage_blob(task_id, seg["sha256"], f"seg_{idx:03d}{seg_name}")
                )
            out_dir = self.store.output_dir(task_id)
            out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            dest = out_dir / "result_final.mp4"
            SegmentedHeadSwapMedia.assemble(seg_paths, source_path, dest, video_frames, has_audio)
            artifact = {
                "name": dest.name,
                "role": "output",
                "sha256": file_sha256(dest),
                "size": dest.stat().st_size,
                "media_type": "video/mp4",
            }
            record.update(
                status="completed",
                error=None,
                artifacts=[artifact],
                updated_at_epoch=self.config.clock(),
            )
            self._cleanup_inputs(task_id)
            self.store.save_job(record)
            return self._public_job(record)
        except Exception as exc:
            record.update(
                status="failed",
                error=f"分段合成失败：{exc}",
                updated_at_epoch=self.config.clock(),
            )
            self._cleanup_inputs(task_id)
            self.store.save_job(record)
            raise AgentError(400, ERROR_REJECTED, f"分段合成失败：{exc}") from exc


class AssembleRequest(BaseModel):
    task_id: str
    source_sha256: str
    source_name: str = Field(default="source.mp4", max_length=255)
    video_frames: int = Field(ge=1)
    has_audio: bool
    segments: list[dict] = Field(min_length=1, max_length=120)


class TranscribeRequest(BaseModel):
    sha256: str
    filename: str = Field(default="reference.wav", max_length=255)


def _bearer_valid(header: str | None, expected: str) -> bool:
    if not header or not expected:
        return False
    prefix = "Bearer "
    if not header.startswith(prefix):
        return False
    supplied = header[len(prefix) :].strip()
    return bool(supplied) and hmac.compare_digest(supplied.encode(), expected.encode())


def create_gpu_agent_app(
    config: GpuAgentConfig, *, gateway=None, soulx_runner=None, transcriber=None, poll: bool = True
):
    service = GpuAgentService(
        config, gateway=gateway, soulx_runner=soulx_runner, transcriber=transcriber
    )
    stopped = threading.Event()

    @asynccontextmanager
    async def lifespan(_app):
        async def watch():
            while not stopped.is_set():
                await asyncio.to_thread(service.poll_all)
                await asyncio.to_thread(service.gpu.tick)
                for _ in range(20):
                    if stopped.is_set():
                        return
                    await asyncio.sleep(0.1)

        poll_task = asyncio.create_task(watch()) if poll else None
        progress_task = asyncio.create_task(service.progress.run()) if poll else None
        try:
            yield
        finally:
            stopped.set()
            if progress_task:
                progress_task.cancel()
                with suppress(asyncio.CancelledError):
                    await progress_task
            if poll_task:
                await poll_task
            service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path.startswith("/v1/") and not _bearer_valid(
            request.headers.get("authorization"), config.token
        ):
            return JSONResponse(
                {"detail": "无效的节点访问令牌", "error_type": "unauthorized"}, status_code=401
            )
        return await call_next(request)

    @app.exception_handler(AgentError)
    async def agent_error(_request, exc: AgentError):
        return JSONResponse(
            {"detail": exc.detail, "error_type": exc.error_type}, status_code=exc.status_code
        )

    @app.exception_handler(ValueError)
    async def value_error(_request, exc: ValueError):
        return JSONResponse({"detail": str(exc), "error_type": ERROR_REJECTED}, status_code=400)

    @app.exception_handler(KeyError)
    async def key_error(_request, exc: KeyError):
        return JSONResponse(
            {"detail": str(exc.args[0] if exc.args else "未找到资源")}, status_code=404
        )

    @app.get("/v1/health")
    def health():
        return service.health()

    @app.get("/v1/capabilities")
    def capabilities():
        return service.capabilities()

    @app.get("/v1/gpu")
    def gpu_status():
        return service.gpu_snapshot()

    @app.post("/v1/gpu/release")
    def gpu_release():
        return service.gpu_release()

    @app.get("/v1/queue")
    def queue_status():
        return service.queue_status()

    @app.head("/v1/blobs/{sha256}")
    def head_blob(sha256: str):
        if not service.store.has_blob(sha256):
            raise HTTPException(status_code=404, detail="Blob 不存在")
        return JSONResponse({}, status_code=200)

    @app.put("/v1/blobs/{sha256}")
    async def put_blob(sha256: str, request: Request):
        validate_sha256(sha256)
        fd, temp_name = tempfile.mkstemp(prefix=".upload-", dir=service.store.blobs_dir)
        temp_path = Path(temp_name)
        total = 0
        try:
            with os.fdopen(fd, "wb") as stream:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_BLOB_BYTES:
                        raise AgentError(413, ERROR_REJECTED, "输入 Blob 超过 250 MiB 上限")
                    stream.write(chunk)
                stream.flush()
            size = await asyncio.to_thread(service.store.commit_blob_file, sha256, temp_path)
            return {"sha256": sha256, "size": size}
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    @app.post("/v1/jobs")
    def submit_job(payload: dict):
        return service.submit_job(payload)

    @app.get("/v1/jobs/{task_id}")
    def get_job(task_id: str):
        return service.get_job(task_id)

    @app.get("/v1/jobs/{task_id}/artifacts/{name}")
    def download_artifact(task_id: str, name: str):
        path = service.store.artifact_path(task_id, name)
        digest = file_sha256(path)
        return FileResponse(
            path,
            media_type=_media_type_for(name),
            filename=name,
            headers={"X-Artifact-SHA256": digest},
        )

    @app.delete("/v1/jobs/{task_id}")
    def delete_job(task_id: str):
        return service.delete_job(task_id)

    @app.post("/v1/transcribe")
    def transcribe(body: TranscribeRequest):
        return service.transcribe(body.sha256, body.filename)

    @app.post("/v1/media/assemble")
    def assemble(body: AssembleRequest):
        return service.assemble_segmented(body.model_dump())

    @app.websocket("/v1/ws")
    async def ws_progress(socket: WebSocket):
        if not _bearer_valid(socket.headers.get("authorization"), config.token):
            await socket.close(code=1008)
            return
        await socket.accept()
        last_sent: dict[str, tuple] = {}
        try:
            while not stopped.is_set():
                active = await asyncio.to_thread(service._active_jobs)
                active_ids = set()
                for record in active:
                    task_id = record["task_id"]
                    active_ids.add(task_id)
                    if record.get("runtime") != "comfy":
                        continue
                    pub = service._public_job(record)
                    progress = pub.get("progress")
                    if not progress:
                        continue
                    signature = (
                        progress.get("phase"),
                        progress.get("value"),
                        progress.get("max"),
                        progress.get("updated_at"),
                        progress.get("connection"),
                    )
                    if last_sent.get(task_id) != signature:
                        last_sent[task_id] = signature
                        await socket.send_json(
                            {"type": "progress", "task_id": task_id, "progress": progress}
                        )
                for stale in list(last_sent.keys()):
                    if stale not in active_ids:
                        last_sent.pop(stale, None)
                await asyncio.sleep(0.25)
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass

    return app


class GpuAgentLauncher:
    KEYS = (
        "GPU_AGENT_TOKEN",
        "GPU_AGENT_HOST",
        "GPU_AGENT_PORT",
        "GPU_AGENT_ID",
        "GPU_AGENT_LABEL",
        "GPU_AGENT_BLOB_MAX_GB",
        "GPU_AGENT_STATE_DIR",
        "COMFY_URL",
    )

    def __init__(self, root: Path, main: Path):
        self.root, self.main = Path(root), Path(main)

    def values(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for base in (self.main, self.root):
            values.update(
                {
                    key: value
                    for key, value in dotenv_values(base / ".env.local", interpolate=False).items()
                    if value is not None
                }
            )
        values.update({key: os.environ[key] for key in self.KEYS if key in os.environ})
        return values

    def initialize(self) -> None:
        if self.values().get("GPU_AGENT_TOKEN"):
            return
        path = self.main / ".env.local"
        if path.is_symlink():
            raise ValueError(".env.local 不能是符号链接")
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\nGPU_AGENT_TOKEN=" + secrets.token_urlsafe(32) + "\n")
        path.chmod(0o600)

    def configuration(self) -> GpuAgentConfig:
        values = self.values()
        token = values.get("GPU_AGENT_TOKEN", "").strip()
        if not token:
            raise ValueError("缺少 GPU_AGENT_TOKEN，请先运行 --init 生成令牌")
        host = values.get("GPU_AGENT_HOST", "127.0.0.1").strip()
        port = int(values.get("GPU_AGENT_PORT", "8190"))
        if not 1 <= port <= 65535:
            raise ValueError("GPU Agent 端口必须在 1 到 65535 之间")
        blob_gb = float(values.get("GPU_AGENT_BLOB_MAX_GB", "10"))
        if blob_gb <= 0:
            raise ValueError("GPU_AGENT_BLOB_MAX_GB 必须大于 0")
        state_dir = (
            Path(values["GPU_AGENT_STATE_DIR"]).expanduser()
            if values.get("GPU_AGENT_STATE_DIR", "").strip()
            else self.main / ".gpu-agent"
        )
        return GpuAgentConfig(
            repo_root=self.root,
            main_root=self.main,
            comfy_dir=self.main / "third_party" / "ComfyUI",
            state_dir=state_dir,
            token=token,
            comfy_url=values.get("COMFY_URL", "http://127.0.0.1:8188"),
            agent_id=values.get("GPU_AGENT_ID", "homepc-4090").strip() or "homepc-4090",
            label=values.get("GPU_AGENT_LABEL", "HomePC RTX 4090").strip() or "HomePC RTX 4090",
            host=host,
            port=port,
            blob_max_bytes=int(blob_gb * 1024**3),
        )

    def run(self) -> None:
        import uvicorn

        parser = argparse.ArgumentParser(description="启动 HomePC GPU Agent")
        parser.add_argument("--init", action="store_true", help="仅生成缺少的 GPU_AGENT_TOKEN")
        args = parser.parse_args()
        self.initialize()
        if args.init:
            print("GPU Agent 令牌配置已就绪（.env.local），未输出令牌。")
            return
        config = self.configuration()
        config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (config.state_dir / "agent.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("GPU Agent 已运行，请使用现有实例") from exc
            print(f">> GPU Agent : http://{config.host}:{config.port} ({config.label})")
            print(f">> ComfyUI   : {config.comfy_url}")
            print(f">> 状态目录  : {config.state_dir}")
            uvicorn.run(
                create_gpu_agent_app(config),
                host=config.host,
                port=config.port,
                proxy_headers=False,
                access_log=False,
                timeout_graceful_shutdown=5,
                ws_max_size=65536,
                ws_max_queue=16,
            )


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    try:
        main = main_checkout(root)
    except RuntimeError:
        main = root
    GpuAgentLauncher(root, main).run()
