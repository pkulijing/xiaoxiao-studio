"""主站本地对口型任务，复用隔离 worker 并持久化主站媒体归属。"""

import json
import math
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from minimax.audio_media import AudioMedia
from minimax.lip_sync import LipSyncRunner
from minimax.lip_sync_geometry import LipSyncGeometry
from minimax.lip_sync_models import lip_sync_models
from minimax.mobile_h3_talking import MobileH3Talking
from minimax.repo_paths import main_checkout


class MobileLipSync:
    def __init__(self, service):
        self.service = service
        self._runner = None
        self.thread = None
        self.closed = False
        self.h3 = MobileH3Talking(self)
        # 主站进程重启后没有可接管的本地任务，不能交给 ComfyUI 核对。
        for job in service.active_jobs():
            if job.get("workflow") == "lip_sync" and not self.h3.is_job(job):
                job.update(status="failed", error="主站已重启，对口型任务中断，请重新生成")
                service._save(job)

    @property
    def runner(self):
        if self._runner is None:
            root = main_checkout(self.service.config.repo_root)
            app = root / "third_party/SoulX-FlashHead"
            self._runner = LipSyncRunner(app, app / ".venv/bin/python")
        return self._runner

    @property
    def busy(self):
        return (self.thread is not None and self.thread.is_alive()) or self.h3.busy

    def models(self):
        return lip_sync_models(main_checkout(self.service.config.repo_root), self.service.gateway)

    def require_model(self, model):
        selected = next(item for item in self.models() if item["id"] == model)
        if not selected["available"]:
            raise ValueError(selected.get("reason") or "所选口播模型尚未就绪")

    def release(self, *, comfy=False):
        with self.service.lock:
            if hasattr(self.service, "voice_calls") and self.service.voice_calls.busy:
                raise ValueError("语音通话占用显卡，请先挂断")
            if hasattr(self.service, "avatar_chat") and self.service.avatar_chat.busy:
                raise ValueError("数字人对话占用显卡，请先结束会话")
            if hasattr(self.service, "live_avatar") and self.service.live_avatar.busy:
                raise ValueError("持续口播正在生成，请先停止或等待完成")
            if self.busy:
                raise ValueError("对口型正在生成，请完成后再释放模型")
            if self._runner is not None:
                self._runner.release()
            if comfy:
                if self.service._queue_job_ids(self.service.gateway.request("GET", "/queue")):
                    raise ValueError("ComfyUI 正在生成，请完成后再释放模型")
                self.service.gateway.request(
                    "POST", "/free", {"unload_models": True, "free_memory": True}
                )

    def close(self):
        with self.service.lock:
            self.closed = True
        if self._runner is not None:
            self._runner.close()
        self.wait()

    def wait(self):
        if self.thread is not None:
            self.thread.join()

    def submit(self, payload):
        model = payload.get("lip_sync_model") or "soulx"
        if model not in {"soulx", "h3"}:
            raise ValueError("不支持的口播模型")
        if model == "h3":
            return self.h3.submit(payload)
        service = self.service
        service.prepare_gpu_task({**payload, "workflow": "lip_sync"})
        with service.lock:
            if self.closed:
                raise ValueError("对口型入口已停止")
            job_id = str(UUID(payload["id"]))
            if job_id != payload["id"]:
                raise ValueError("任务 ID 格式无效")
            try:
                return service.get_job(job_id)
            except KeyError:
                pass
            self.require_model("soulx")
            if self.busy:
                raise ValueError("对口型正在生成，请完成后再提交")
            if service.active_jobs():
                raise ValueError("已有生成任务，请完成或核对状态后再运行对口型")
            picture_id, audio_id = payload.get("target_id"), payload.get("reference_id")
            if not picture_id or not audio_id:
                raise ValueError("请先选择人物图片和语音")
            picture, audio = service._file(picture_id), service._file(audio_id)
            if picture["media_type"] != "image/png" or not audio["media_type"].startswith("audio/"):
                raise ValueError("请选择人物图片与语音输入")
            image_path, audio_path = service.file_path(picture_id), service.file_path(audio_id)
            geometry = LipSyncGeometry.from_size(picture["width"], picture["height"])
            info = AudioMedia.inspect(audio_path, max_duration=60)
            if not math.isfinite(info.duration) or not 0 < info.duration <= 60:
                raise ValueError("语音须为 0–60 秒，不会自动截断")
            # 在登记任务前建立运行实例，初始化失败不会留下排队记录。
            self._runner = self.runner
            job = {
                "id": job_id,
                "workflow": "lip_sync",
                "lip_sync_model": "soulx",
                "prompt": "",
                "seed": 0,
                "seconds": info.duration,
                "output_width": geometry.output_size[0],
                "output_height": geometry.output_size[1],
                "target_id": picture_id,
                "reference_id": audio_id,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "status": "queued",
                "error": None,
                "inputs": [],
                "outputs": [],
                "graph": {},
            }
            service.db.execute(
                "INSERT INTO jobs(id,body,status) VALUES(?,?,?)",
                (job_id, json.dumps(job, ensure_ascii=False), job["status"]),
            )
            for file_id in (picture_id, audio_id):
                service.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, file_id, "inputs"))
            service.db.commit()
            self.thread = threading.Thread(
                target=self._generate, args=(job_id, image_path, audio_path), name="lip-sync"
            )
            try:
                self.thread.start()
            except RuntimeError as exc:
                job.update(status="failed", error=f"无法启动对口型：{exc}")
                service._save(job)
                raise ValueError(job["error"]) from exc
            return service.get_job(job_id)

    def _generate(self, job_id, image, audio):
        service = self.service
        try:
            with service.lock:
                job = service.get_job(job_id)
                job.update(status="running", error=None)
                service._save(job)
            # Runner 自带模型日志和临时媒体；只把最终视频纳入主站输出目录。
            with tempfile.TemporaryDirectory(prefix="mobile-lip-sync-") as temporary:
                result = self.runner.run(image, audio, Path(temporary) / "result")
                with service.lock:
                    job = service.get_job(job_id)
                    destination = service._path(
                        {"kind": "output", "path": f"{job_id}/result_00001.mp4"}
                    )
                    destination.parent.mkdir(mode=0o700, exist_ok=True)
                    shutil.copyfile(result, destination)
                    service._output_file(job, f"{job_id}/{destination.name}")
                    job.update(status="completed", error=None)
                    service._save(job)
        except Exception as exc:
            with service.lock:
                job = service.get_job(job_id)
                job.update(status="failed", error=f"对口型失败：{exc}")
                service._save(job)
