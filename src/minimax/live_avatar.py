"""持久化持续口播会话；本地进程不在网站重启后盲目重放。"""

import math
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from minimax.gpu_coordinator import gpu_operation
from minimax.live_avatar_runner import LiveAvatarRunner
from minimax.media_probe import MediaProbe


class LiveAvatar:
    def __init__(self, service):
        self.service = service
        self._runner = None
        self.thread = None
        self.closed = False
        self.cancel = threading.Event()
        for job in service.active_jobs():
            if job.get("workflow") == "live_avatar":
                job.update(
                    status="failed",
                    live_phase="interrupted",
                    error="网站已重启，会话已中断；已完成片段保留，请新建会话继续",
                )
                service._save(job)

    @property
    def runner(self):
        if self._runner is None:
            self._runner = LiveAvatarRunner(self.service.config.repo_root)
        return self._runner

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def wait(self):
        if self.thread is not None:
            self.thread.join(timeout=12)
            if self.thread.is_alive():
                raise RuntimeError("持续口播尚未停止，保留数据库等待资源回收")

    def close(self):
        self.closed = True
        self.cancel.set()
        if self._runner:
            self._runner.close()
        self.wait()

    def capabilities(self):
        reason, llm_reason = None, None
        try:
            self.runner.require_ready()
        except (ValueError, OSError, RuntimeError) as error:
            reason = str(error)
        if self.service.remote is not None:
            reason = "当前为远程算力模式，持续口播将在下一阶段接入"
        try:
            llm_available = self.runner.text_source().available
        except (ValueError, OSError):
            llm_available = False
            llm_reason = "服务端LLM配置格式无效"
        return {
            "available": reason is None,
            "reason": reason,
            "llm_available": llm_available,
            "llm_reason": llm_reason or (None if llm_available else "尚未配置LLM地址、模型和密钥"),
        }

    def stop(self, job_id):
        with self.service.lock:
            job = self.service.get_job(job_id)
            if job["workflow"] != "live_avatar" or job["hidden"]:
                raise ValueError("找不到可停止的口播会话")
            if job["status"] in self.service.ACTIVE:
                job.update(stop_requested=True, live_phase="stopping")
                self.service._save(job)
                self.cancel.set()
            return self.service.get_job(job_id)

    @gpu_operation
    def submit(self, payload):
        service = self.service
        if service.remote is not None:
            raise ValueError("当前为远程算力模式，持续口播将在下一阶段接入")
        service.prepare_gpu_task({**payload, "workflow": "live_avatar"})
        with service.lock:
            job_id = str(UUID(payload["id"]))
            if job_id != payload["id"]:
                raise ValueError("任务ID无效")
            try:
                return service.get_job(job_id)
            except KeyError:
                pass
            prompt, instruct = payload.get("prompt"), payload.get("instruct")
            source = payload.get("live_source", "text")
            mode = payload.get("voice_mode") or "description"
            if mode not in {"description", "reference"}:
                raise ValueError("请选择参考音频或文字设计音色")
            if instruct is None and mode == "reference":
                instruct = ""
            if payload.get("audio_model") not in (None, "breeze2"):
                raise ValueError("持续口播使用Breeze TTS 2，请刷新页面后重试")
            if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 8000:
                raise ValueError("请填写1–8000字口播正文或主题")
            if (
                not isinstance(instruct, str)
                or len(instruct.strip()) > 1000
                or (mode == "description" and not instruct.strip())
            ):
                raise ValueError("请填写1–1000字音色描述")
            reference, reference_text = None, payload.get("reference_text", "")
            if mode == "reference":
                reference = service._file(payload.get("reference_id"))
                if not reference["media_type"].startswith("audio/"):
                    raise ValueError("请选择音频作为口播声音参考")
                service.file_path(reference["id"])
                if reference.get("duration") is None or not 0.3 <= reference["duration"] <= 30:
                    raise ValueError("口播参考音须为0.3–30秒；较长素材请先制作参考音")
                if (
                    not isinstance(reference_text, str)
                    or not 1 <= len(reference_text.strip()) <= 1000
                ):
                    raise ValueError("请识别或填写1–1000字参考音实际文字")
            if source not in {"text", "llm"} or payload.get("language", "Chinese") not in {
                "Chinese",
                "English",
            }:
                raise ValueError("请选择支持的文本来源与语言")
            if self.closed or self.busy or service.active_jobs():
                raise ValueError("已有生成任务，请等待完成或核对状态")
            if service._queue_job_ids(service.gateway.request("GET", "/queue")):
                raise ValueError("ComfyUI已有任务，请等待完成")
            picture = service._file(payload.get("target_id"))
            if (
                picture["media_type"] != "image/png"
                or min(picture["width"], picture["height"]) < 128
            ):
                raise ValueError("请选择至少128像素的清晰单人人像")
            image = service.file_path(picture["id"])
            self.runner.require_ready()
            if source == "llm" and not self.runner.text_source().available:
                raise ValueError("请先在服务端配置LLM地址、模型和密钥")
            self.cancel.clear()
            job = {
                "id": job_id,
                "workflow": "live_avatar",
                "prompt": prompt.strip(),
                "instruct": instruct.strip(),
                "voice_mode": mode,
                "reference_id": reference["id"] if reference else None,
                "reference_text": reference_text.strip() if reference else "",
                "language": payload.get("language", "Chinese"),
                "live_source": source,
                "audio_model": "breeze2",
                "live_video_model": "soulx_lite",
                "target_id": picture["id"],
                "seed": 42,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "status": "queued",
                "live_phase": "loading",
                "error": None,
                "live_chunks": [],
                "spoken_text": "",
                "seconds": 0,
                "speech_seconds": 0,
                "sentence_count": 0,
                "stop_requested": False,
                "graph": {},
            }
            service.origins.insert_job(job)
            service.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, picture["id"], "inputs"))
            if reference:
                service.db.execute(
                    "INSERT INTO refs VALUES(?,?,?)", (job_id, reference["id"], "inputs")
                )
            service.db.commit()
            self.thread = threading.Thread(
                target=self._generate, args=(job_id, image), name="live-avatar"
            )
            try:
                self.thread.start()
            except RuntimeError:
                job.update(status="failed", live_phase="failed", error="无法启动口播会话")
                service._save(job)
                raise
            return service.get_job(job_id)

    def register(self, job, relative, seconds=None):
        service = self.service
        path = service._path({"kind": "output", "path": relative})
        file = service._register(
            "output", relative, 0, 0, "video/mp4", origin=service.origins.job_origin(job["id"])
        )
        service.db.execute(
            "INSERT OR IGNORE INTO refs VALUES(?,?,?)", (job["id"], file["id"], "outputs")
        )
        service.db.commit()
        if job.get("cleanup_requested") or job.get("delete_outputs_pending"):
            return file
        width, height, duration = MediaProbe.video(path, min_duration=0.001, max_duration=1800.05)
        if (width, height) != (512, 512) or seconds is None or abs(duration - seconds) > 0.041:
            raise ValueError("口播片段尺寸或时长与输出时钟不符")
        service.db.execute(
            "UPDATE files SET width=?,height=?,duration=? WHERE id=?",
            (width, height, duration, file["id"]),
        )
        service.db.commit()
        return service._public_file(service._file(file["id"]))

    def _generate(self, job_id, image):
        service, started = self.service, self.service.config.monotonic()

        def check():
            with service.lock:
                job = service.get_job(job_id)
                if (
                    self.closed
                    or self.cancel.is_set()
                    or job["hidden"]
                    or job.get("stop_requested")
                    or job["status"] not in service.ACTIVE
                ):
                    raise InterruptedError("口播已停止；已完成片段保留")

        try:
            with service.lock:
                job = service.get_job(job_id)
                job["status"] = "running"
                service._save(job)
            with tempfile.TemporaryDirectory(prefix="minimax-live-") as temporary:
                folder = Path(temporary)

                def emit(event):
                    check()
                    with service.lock:
                        job = service.get_job(job_id)
                        if event["event"] == "phase":
                            job["live_phase"] = event["phase"]
                        elif event["event"] == "sentence":
                            job["spoken_text"] += event["text"] + "\n"
                            job["sentence_count"] += 1
                            job["speech_seconds"] += event["seconds"]
                            job["tts_seconds"] = (
                                job.get("tts_seconds", 0) + event["compute_seconds"]
                            )
                            if job["speech_seconds"] > 1800:
                                raise ValueError("本次口播已达到30分钟限制，已完成片段保留")
                        elif event["event"] == "chunk":
                            index, duration = event["index"], event["seconds"]
                            if (
                                type(index) is not int
                                or index != len(job["live_chunks"])
                                or not math.isfinite(duration)
                                or not 0 < duration <= 2.88
                            ):
                                raise ValueError("口播片段序号或时长无效")
                            source = Path(event["path"])
                            if (
                                source.is_symlink()
                                or not source.resolve().is_relative_to(folder.resolve())
                                or not source.is_file()
                            ):
                                raise ValueError("口播片段不属于本次会话")
                            relative = f"{job_id}/result_chunk_{index:04}.mp4"
                            destination = service._path({"kind": "output", "path": relative})
                            destination.parent.mkdir(mode=0o700, exist_ok=True)
                            shutil.copyfile(source, destination)
                            file = self.register(job, relative, duration)
                            ready = service.config.monotonic() - started
                            job["live_chunks"].append(
                                {
                                    "index": index,
                                    "file_id": file["id"],
                                    "seconds": duration,
                                    "ready_after_seconds": ready,
                                    "compute_seconds": event["compute_seconds"],
                                    "export_seconds": event["export_seconds"],
                                }
                            )
                            job["seconds"] = round(
                                sum(row["seconds"] for row in job["live_chunks"]), 6
                            )
                            job.setdefault("first_chunk_seconds", ready)
                            source.unlink()
                            job["live_phase"] = "generating"
                        service._save(job)

                with service.lock:
                    native_job = service.get_job(job_id)
                    if native_job.get("voice_mode") == "reference":
                        native_job = {
                            **native_job,
                            "_reference_path": str(service.file_path(native_job["reference_id"])),
                        }
                self.runner.run(native_job, image, folder, emit, check)
                check()
                with service.lock:
                    job = service.get_job(job_id)
                    if not job["live_chunks"]:
                        raise ValueError("本次没有生成可播放片段")
                    paths = [service.file_path(row["file_id"]) for row in job["live_chunks"]]
                    output = service._path({"kind": "output", "path": f"{job_id}/result_final.mp4"})
                    job["live_phase"] = "merging"
                    service._save(job)
                self.runner.assemble(paths, output, check)
                check()
                with service.lock:
                    job = service.get_job(job_id)
                    file = self.register(job, f"{job_id}/{output.name}", job["seconds"])
                    job.update(
                        status="completed",
                        live_phase="completed",
                        final_id=file["id"],
                        elapsed_seconds=service.config.monotonic() - started,
                    )
                    service._save(job)
        except Exception as error:
            with service.lock:
                job = service.get_job(job_id)
                job.update(
                    status="failed",
                    live_phase="stopped" if isinstance(error, InterruptedError) else "failed",
                    error=str(error)[:1000],
                )
                service._save(job)
        finally:
            if self._runner:
                try:
                    self._runner.close()
                except Exception as error:
                    service.gpu.fail("live", error)
