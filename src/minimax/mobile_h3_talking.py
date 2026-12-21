"""主站 H3 口播的准备和收尾；生成交由既有 ComfyUI 持久任务机制。"""

import math
import secrets
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from PIL import Image, ImageOps

from minimax.audio_media import AudioMedia
from minimax.gpu_coordinator import GpuBusyError, gpu_operation
from minimax.h3_talking_media import H3TalkingMedia
from minimax.h3_talking_workflow import H3_TALKING_MAX_SECONDS, H3TalkingWorkflow


class MobileH3Talking:
    def __init__(self, parent):
        self.parent = parent
        self.service = parent.service

    @staticmethod
    def is_job(job):
        return job.get("workflow") == "lip_sync" and job.get("lip_sync_model") == "h3"

    @property
    def busy(self):
        return any(self.is_job(job) for job in self.service.active_jobs())

    def paths(self, job):
        job_id = str(UUID(job["id"]))
        if job_id != job["id"]:
            raise ValueError("H3 任务 ID 无效")
        service = self.service
        return (
            service._path({"kind": "input", "path": f"{job_id}/h3-image.png"}),
            service._path({"kind": "input", "path": f"{job_id}/h3-audio.wav"}),
        )

    @gpu_operation
    def submit(self, payload):
        service = self.service
        service.prepare_gpu_task({**payload, "workflow": "lip_sync"})
        with service.lock:
            if self.parent.closed:
                raise ValueError("对口型入口已停止")
            job_id = str(UUID(payload["id"]))
            if job_id != payload["id"]:
                raise ValueError("任务 ID 格式无效")
            try:
                return service.get_job(job_id)
            except KeyError:
                pass
            if self.parent.busy:
                raise GpuBusyError("对口型正在生成，请完成后再提交")
            if service.active_jobs():
                raise GpuBusyError("已有生成任务，请完成或核对状态后再运行对口型")
            self.parent.require_model("h3")
            if service.remote is None and service._queue_job_ids(
                service.gateway.request("GET", "/queue")
            ):
                raise GpuBusyError("ComfyUI 已有任务，请等待完成后运行 H3 对口型")
            picture_id, audio_id = payload.get("target_id"), payload.get("reference_id")
            if not picture_id or not audio_id:
                raise ValueError("请先选择人物图片和语音")
            picture, audio = service._file(picture_id), service._file(audio_id)
            if picture["media_type"] != "image/png" or not audio["media_type"].startswith("audio/"):
                raise ValueError("请选择人物图片与语音输入")
            image_path, audio_path = service.file_path(picture_id), service.file_path(audio_id)
            geometry = H3TalkingMedia.geometry(picture["width"], picture["height"])
            info = AudioMedia.inspect(audio_path, max_duration=H3_TALKING_MAX_SECONDS)
            if (
                not math.isfinite(info.duration)
                or not 0.3 <= info.duration <= H3_TALKING_MAX_SECONDS
            ):
                raise ValueError(f"H3 语音须为 0.3–{H3_TALKING_MAX_SECONDS} 秒，不会自动截断")
            prompt = payload.get("prompt", "").strip()
            if len(prompt) > 8000:
                raise ValueError("表演描述过长")
            seed = payload.get("seed")
            seed = secrets.randbelow(2**32) if seed is None else seed
            if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
                raise ValueError("seed 必须在 0 到 4294967295 之间")
            was_waiting = service.task_queue.handing_off(job_id)
            job = {
                "id": job_id,
                "workflow": "lip_sync",
                "lip_sync_model": "h3",
                "prompt": prompt,
                "seed": seed,
                "seconds": info.duration,
                "output_width": geometry.output_size[0],
                "output_height": geometry.output_size[1],
                "source_width": picture["width"],
                "source_height": picture["height"],
                "target_id": picture_id,
                "reference_id": audio_id,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "status": "submitting",
                "error": None,
                "inputs": [],
                "outputs": [],
                "graph": {},
                "prepared_h3": service.remote is None,
                **({"remote_agent": True} if service.remote is not None else {}),
            }
            service.origins.insert_job(job)
            for file_id in (picture_id, audio_id):
                service.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, file_id, "inputs"))
            service.db.commit()
            service.sending.add(job_id)
        try:
            if service.remote is not None:
                return service._send_remote(
                    job,
                    "lip_sync_h3",
                    {"prompt": prompt, "seed": seed},
                    {"target": picture_id, "reference": audio_id},
                    original_payload=payload,
                    was_waiting=was_waiting,
                )
            prepared_image, prepared_audio = self.paths(job)
            prepared_image.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with Image.open(image_path) as image:
                geometry.prepare(ImageOps.exif_transpose(image)).save(prepared_image)
            AudioMedia.prepare(audio_path, prepared_audio, max_duration=H3_TALKING_MAX_SECONDS)
            graph = H3TalkingWorkflow(
                image=f"minimax-mobile/{job_id}/h3-image.png",
                audio=f"minimax-mobile/{job_id}/h3-audio.wav",
                prompt=H3TalkingWorkflow.prompt
                + (" Performance direction: " + prompt if prompt else ""),
                seed=seed,
                seconds=info.duration,
                width=geometry.canvas_size[0],
                height=geometry.canvas_size[1],
                filename_prefix=f"minimax-mobile/{job_id}/h3_raw",
            ).build()
            with service.lock:
                job = service.get_job(job_id)
                job["graph"] = graph
                service._save(job)
            return service._send(job, graph)
        except Exception as exc:
            with service.lock:
                job = service.get_job(job_id)
                job.update(status="failed", error=f"H3 视频准备失败：{exc}")
                self.cleanup(job)
                service._save(job)
            raise
        finally:
            with service.lock:
                service.sending.discard(job_id)

    def collect(self, job, record):
        service = self.service
        if job.get("delete_outputs_pending"):
            return
        folder = service._path({"kind": "output", "path": job["id"]})
        destination = service._path({"kind": "output", "path": f"{job['id']}/result_00001.mp4"})
        geometry = H3TalkingMedia.geometry(job["source_width"], job["source_height"])
        if not destination.exists():
            items = record.get("outputs", {}).get("92", {}).get("images", [])
            if len(items) != 1:
                raise ValueError("H3 完成但没有唯一可读取的原始视频")
            item = items[0]
            name = item.get("filename", "")
            if (
                item.get("type") != "output"
                or item.get("subfolder") != f"minimax-mobile/{job['id']}"
                or Path(name).name != name
                or not name.startswith("h3_raw_")
                or not name.endswith(".mp4")
            ):
                raise ValueError("H3 结果不属于该任务的专用目录")
            raw = service._path({"kind": "output", "path": f"{job['id']}/{name}"})
            _, audio = self.paths(job)
            with tempfile.TemporaryDirectory(prefix="h3-finish-", dir=folder) as temporary:
                staged = Path(temporary) / "video.mp4"
                try:
                    H3TalkingMedia.finish(raw, audio, staged, geometry, job["seconds"])
                except subprocess.SubprocessError as exc:
                    raise ValueError("H3 视频媒体处理失败，请检查解码或编码日志") from exc
                staged.replace(destination)
        # 原始视频不入库，只有已裁尾并配回原声的最终视频可供下载。
        service._output_file(job, f"{job['id']}/{destination.name}")

    def cleanup(self, job):
        if not job.get("prepared_h3") or job.get("prepared_reclaimed"):
            return
        try:
            paths = self.paths(job)
            for path in paths:
                path.unlink(missing_ok=True)
            if paths[0].parent.exists() and not any(paths[0].parent.iterdir()):
                paths[0].parent.rmdir()
            folder = self.service._path({"kind": "output", "path": job["id"]})
            for raw in folder.glob("h3_raw_*.mp4"):
                self.service._path({"kind": "output", "path": f"{job['id']}/{raw.name}"}).unlink()
            job["prepared_reclaimed"] = True
            job.pop("prepared_cleanup_error", None)
        except (OSError, ValueError) as exc:
            job["prepared_cleanup_error"] = str(exc)
