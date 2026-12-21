"""以原片重叠帧区间逐段续接长视频动作迁移，成功片段与衔接帧持久保留。"""

import re
import secrets
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
from PIL import Image

from minimax.gpu_coordinator import GpuBusyError
from minimax.media_probe import MediaProbe
from minimax.motion_transfer_media import MotionTransferMedia
from minimax.segmented_motion_transfer_media import SegmentedMotionTransferMedia


class SegmentedMotionTransfer:
    MAX_BYTES = SegmentedMotionTransferMedia.MAX_BYTES

    def __init__(self, service):
        self.service = service

    @staticmethod
    def is_job(job):
        return job.get("workflow") == "video_motion_transfer" and isinstance(
            job.get("segments"), list
        )

    @property
    def busy(self):
        return any(self.is_job(job) for job in self.service.active_jobs())

    def source(self, payload):
        service = self.service
        identifier = payload.get("target_id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("请选择动作原视频")
        row = service._file(identifier)
        if row["kind"] not in {"input", "output"} or row["media_type"] != "video/mp4":
            raise ValueError("动作视频请选择视频，角色图片请选择图片")
        return SegmentedMotionTransferMedia.inspect(service.file_path(identifier))

    def is_long(self, payload):
        return self.source(payload).frame_count > MotionTransferMedia.MAX_FRAMES

    def submit(self, payload):
        service = self.service
        service.require_motion_transfer()
        service.prepare_gpu_task(payload)
        info = self.source(payload)
        with service.lock:
            identifier = payload["id"]
            if str(UUID(identifier)) != identifier:
                raise ValueError("任务ID格式无效")
            try:
                return service.get_job(identifier)
            except KeyError:
                pass
            if service.active_jobs() or (
                service.remote.queue_status()["job_ids"]
                if service.remote is not None
                else service._queue_job_ids(service.gateway.request("GET", "/queue"))
            ):
                raise GpuBusyError("已有生成任务，请等待完成或核对状态")
            reference = service._file(payload.get("reference_id"))
            if (
                reference["kind"] not in {"input", "output"}
                or reference["media_type"] != "image/png"
            ):
                raise ValueError("动作视频请选择视频，角色图片请选择图片")
            service.file_path(reference["id"])
            prompt = payload.get("prompt", "").strip()
            if len(prompt) > 8000:
                raise ValueError("提示词过长")
            seed = payload.get("seed")
            if seed is None:
                seed = secrets.randbelow(2**32)
            if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32:
                raise ValueError("seed 必须在 0 到 4294967295 之间")
            segments = SegmentedMotionTransferMedia.plan(info)
            for segment in segments:
                segment.update(status="pending", attempt=0, seed=seed)
            out_w, out_h = MotionTransferMedia.target_size(info.width, info.height)
            job = {
                "id": identifier,
                "workflow": "video_motion_transfer",
                "prompt": prompt,
                "seed": seed,
                "target_id": payload["target_id"],
                "reference_id": reference["id"],
                "segments": segments,
                "current_index": 0,
                "revision": 0,
                "seconds": info.frame_count / SegmentedMotionTransferMedia.FPS,
                "video_frames": info.frame_count,
                "video_has_audio": info.has_audio,
                "source_size": [info.width, info.height],
                "output_size": [out_w, out_h],
                "status": "submitting",
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "inputs": [],
                "outputs": [],
                "graph": {},
                "error": None,
            }
            service.origins.insert_job(job)
            for file_id in {job["target_id"], reference["id"]}:
                service.db.execute(
                    "INSERT INTO refs VALUES(?,?,?)", (identifier, file_id, "inputs")
                )
            service.db.commit()
        self.refresh(job)
        return service.get_job(identifier)

    def prepared_path(self, job, segment):
        expected = (
            f"minimax-mobile/{job['id']}/source_s{segment['index']}_a{segment['attempt']}.mp4"
        )
        if segment.get("prepared_video") != expected or str(UUID(job["id"])) != job["id"]:
            raise ValueError("分段临时文件不属于本任务")
        return self.service._path(
            {"kind": "input", "path": expected.removeprefix("minimax-mobile/")}
        )

    def cleanup(self, job):
        if job["status"] in self.service.ACTIVE:
            return
        errors = []
        for segment in job["segments"]:
            if not segment.get("prepared_video"):
                continue
            try:
                path = self.prepared_path(job, segment)
                path.unlink(missing_ok=True)
                with suppress(FileNotFoundError, OSError):
                    path.parent.rmdir()
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        # failed 状态须保留已完成段的 tail_s*.png 供点击「继续」时喂入下一段 continue_motion。
        if (
            job["status"] == "completed"
            or job.get("hidden")
            or job.get("cleanup_requested")
            or job.get("delete_outputs_pending")
        ):
            try:
                if str(UUID(job["id"])) == job["id"]:
                    folder = self.service._path({"kind": "output", "path": job["id"]})
                    if folder.is_dir():
                        for tail in folder.glob("tail_s*_a*_*.png"):
                            tail.unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        job["prepared_reclaimed"] = not errors
        if errors:
            job["prepared_cleanup_error"] = "；".join(errors)
        else:
            job.pop("prepared_cleanup_error", None)

    def _start(self, identifier):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            segment = job["segments"][job["current_index"]]
            continue_motion = None
            if segment["index"] > 0:
                previous = job["segments"][segment["index"] - 1]
                if previous["status"] != "completed" or not previous.get("tail_path"):
                    raise ValueError("前段尚未完成或缺少衔接帧，不能续接")
                tail_file = service._path({"kind": "output", "path": previous["tail_path"]})
                if not tail_file.is_file():
                    raise ValueError("前段衔接帧不存在，不能续接")
                continue_motion = f"minimax-mobile/{previous['tail_path']} [output]"
            segment["prepared_video"] = (
                f"minimax-mobile/{identifier}/source_s{segment['index']}_a{segment['attempt']}.mp4"
            )
            job.update(prepared_video=segment["prepared_video"], prepared_reclaimed=False)
            destination = self.prepared_path(job, segment)
            source = service.file_path(job["target_id"])
            reference = service._file(job["reference_id"])
            reference_path = (
                "minimax-mobile/"
                + reference["path"]
                + (" [output]" if reference["kind"] == "output" else "")
            )
            service.file_path(reference["id"])
            is_last = segment["index"] == len(job["segments"]) - 1
            tail_prefix = (
                None
                if is_last
                else f"minimax-mobile/{identifier}/tail_s{segment['index']}_a{segment['attempt']}"
            )
            segment["status"] = job["status"] = "submitting"
            service._save(job)
        if service.remote is not None:
            with service.lock:
                job = service.get_job(identifier)
                segment = job["segments"][job["current_index"]]
                continue_path = None
                if segment["index"] > 0:
                    previous = job["segments"][segment["index"] - 1]
                    if previous["status"] != "completed" or not previous.get("tail_path"):
                        raise ValueError("前段尚未完成或缺少衔接帧，不能续接")
                    continue_path = service._path({"kind": "output", "path": previous["tail_path"]})
                    if not continue_path.is_file():
                        raise ValueError("前段衔接帧不存在，不能续接")
                source = service.file_path(job["target_id"])
                reference_path = service.file_path(job["reference_id"])
                is_last = segment["index"] == len(job["segments"]) - 1
                if job.get("stop_requested") or job["hidden"]:
                    job.update(status="failed", error="已停止后续分段，已完成片段保留")
                    self.cleanup(job)
                    service._save(job)
                    return
                backend = str(uuid4())
                segment.update(backend_id=backend, status="submitting")
                job.update(status="submitting", graph={}, error=None, remote_agent=True)
                service._save(job)
            from minimax.gpu_coordinator import GpuBusyError, GpuReleaseError, GpuUnavailableError
            from minimax.mobile_service import MobileRejected

            output_size = None
            try:
                remote_inputs = {
                    "target": {
                        "sha256": service.remote.ensure_blob(source),
                        "filename": source.name,
                    },
                    "reference": {
                        "sha256": service.remote.ensure_blob(reference_path),
                        "filename": reference_path.name,
                    },
                }
                if continue_path is not None:
                    remote_inputs["continue_motion"] = {
                        "sha256": service.remote.ensure_blob(continue_path),
                        "filename": continue_path.name,
                    }
                response = service.remote.submit_job(
                    {
                        "task_id": backend,
                        "workflow": "video_motion_transfer_segment",
                        "params": {
                            "prompt": job["prompt"],
                            "seed": segment["seed"],
                            "segment": segment,
                            "is_last": is_last,
                        },
                        "inputs": remote_inputs,
                    }
                )
                status = response.get("status", "queued")
                error = response.get("error")
                output_size = (response.get("metrics") or {}).get("output_size")
            except (GpuBusyError, GpuUnavailableError, GpuReleaseError, MobileRejected) as exc:
                status, error = "failed", str(exc)
            except (httpx.HTTPError, OSError, ValueError):
                status, error = "unknown", "本段提交结果待核对，不会自动重发"
            with service.lock:
                job = service.get_job(identifier)
                job["segments"][job["current_index"]]["status"] = status
                if output_size:
                    job["output_size"] = output_size
                job.update(status=status, error=error)
                if status == "failed":
                    self.cleanup(job)
                service._save(job)
            return
        # 未持久化 backend_id 的准备步骤尚未发往 ComfyUI，可在重启后安全重做。
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.unlink(missing_ok=True)
        info = SegmentedMotionTransferMedia.prepare(source, destination, segment)
        graph = service.workflows.build(
            "video_motion_transfer",
            prompt=job["prompt"],
            seed=segment["seed"],
            target=segment["prepared_video"],
            reference=reference_path,
            video_info=info,
            continue_motion=continue_motion,
            tail_prefix=tail_prefix,
            prefix=f"minimax-mobile/{identifier}/result_s{segment['index']}_a{segment['attempt']}",
        )
        with service.lock:
            job = service.get_job(identifier)
            segment = job["segments"][job["current_index"]]
            if job.get("stop_requested") or job["hidden"]:
                job.update(status="failed", error="已停止后续分段，已完成片段保留")
                self.cleanup(job)
                service._save(job)
                return
            backend = str(uuid4())
            segment.update(backend_id=backend, status="submitting")
            job.update(graph=graph, output_size=[info.width, info.height], error=None)
            # 发送前保存 backend_id，响应丢失或重启只核对原 ID，绝不自动重发。
            service._save(job)
        from minimax.mobile_service import MobileRejected

        try:
            response = service.gateway.request(
                "POST", "/prompt", {"prompt_id": backend, "prompt": graph}
            )
            if (
                not isinstance(response, dict)
                or response.get("prompt_id") != backend
                or response.get("node_errors")
                or response.get("error")
            ):
                raise ValueError("ComfyUI未确认本段提交")
            status, error = "queued", None
        except MobileRejected as exc:
            status, error = "failed", str(exc)
        except (httpx.HTTPError, OSError, ValueError):
            status, error = "unknown", "本段提交结果待核对，不会自动重发"
        with service.lock:
            job = service.get_job(identifier)
            job["segments"][job["current_index"]]["status"] = status
            job.update(status=status, error=error)
            if status == "failed":
                self.cleanup(job)
            service._save(job)

    def register(self, job, relative, *, frames=None, audio=None):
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
        if frames is None or audio is None:
            raise ValueError("缺少分段输出验收参数")
        width, height, duration = MediaProbe.head_swap(
            path, expected_frames=frames, expected_audio=audio
        )
        if [width, height] != job["output_size"]:
            raise ValueError("动作迁移分段画幅不符")
        service.db.execute(
            "UPDATE files SET width=?,height=?,duration=? WHERE id=?",
            (width, height, duration, file["id"]),
        )
        service.db.commit()
        return service._public_file(service._file(file["id"]))

    def _validate_output_item(self, items, identifier, prefix, suffix, error_label):
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError(error_label)
        item = items[0]
        filename = item.get("filename", "")
        if (
            item.get("type") != "output"
            or item.get("subfolder") != f"minimax-mobile/{identifier}"
            or not re.fullmatch(
                re.escape(prefix) + r"[A-Za-z0-9_.-]+" + re.escape(suffix), filename
            )
        ):
            raise ValueError("分段结果不属于本次任务")
        return f"{identifier}/{filename}"

    def _poll(self, identifier):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            segment = job["segments"][job["current_index"]]
            backend = segment["backend_id"]
            is_last = segment["index"] == len(job["segments"]) - 1
        if service.remote is not None:
            remote_job = service.remote.get_job(backend)
            rstatus = remote_job.get("status")
            if rstatus in service.ACTIVE and remote_job.get("progress"):
                service.progress.update(backend, remote_job["progress"])
            if rstatus == "failed":
                with service.lock:
                    job = service.get_job(identifier)
                    job["segments"][job["current_index"]]["status"] = "failed"
                    job.update(
                        status="failed",
                        error=remote_job.get("error") or "本段生成失败，成功片段保留，可继续重试",
                    )
                    self.cleanup(job)
                    service._save(job)
                return False
            if rstatus == "completed":
                try:
                    metrics = remote_job.get("metrics") or {}
                    artifacts = remote_job.get("artifacts", [])
                    video_item = next((a for a in artifacts if a.get("role") == "output"), None)
                    if not video_item:
                        raise ValueError("本段缺少唯一视频输出")
                    tail_item = (
                        None
                        if is_last
                        else next((a for a in artifacts if a.get("role") == "tail"), None)
                    )
                    if not is_last and not tail_item:
                        raise ValueError("本段缺少唯一衔接尾帧")
                    tag = f"s{segment['index']}_a{segment['attempt']}"
                    relative = f"{identifier}/result_{tag}_{video_item['name']}"
                    dest = service._path({"kind": "output", "path": relative})
                    service.remote.download_artifact(
                        backend, video_item["name"], video_item["sha256"], dest
                    )
                    tail_relative = None
                    if tail_item is not None:
                        tail_relative = f"{identifier}/tail_{tag}_{tail_item['name']}"
                        tail_dest = service._path({"kind": "output", "path": tail_relative})
                        service.remote.download_artifact(
                            backend, tail_item["name"], tail_item["sha256"], tail_dest
                        )
                        with Image.open(tail_dest) as picture:
                            picture.verify()
                    with service.lock:
                        job = service.get_job(identifier)
                        if metrics.get("output_size"):
                            job["output_size"] = metrics["output_size"]
                        segment = job["segments"][job["current_index"]]
                        file = self.register(job, relative, frames=segment["frames"], audio=False)
                        segment.update(status="completed", file_id=file["id"], video_path=relative)
                        if tail_relative is not None:
                            segment["tail_path"] = tail_relative
                        job.update(status="running", error=None)
                        service._save(job)
                    with suppress(Exception):
                        service.remote.delete_job(backend)
                except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
                    with service.lock:
                        job = service.get_job(identifier)
                        job["segments"][job["current_index"]]["status"] = "failed"
                        job.update(status="failed", error=f"本段结果无效，成功片段保留：{exc}")
                        self.cleanup(job)
                        service._save(job)
                    return False
                return True
            with service.lock:
                job = service.get_job(identifier)
                if rstatus in {"queued", "running"}:
                    job.update(status=rstatus, error=None)
                    job["segments"][job["current_index"]]["status"] = rstatus
                elif job["hidden"] and rstatus == "unknown":
                    job.update(status="failed", error="作业已删除，算力节点无原任务，已退役")
                    self.cleanup(job)
                else:
                    job.update(status="unknown", error="算力节点暂时查不到本段任务，未自动重发")
                service._save(job)
            return False
        history = service.gateway.request("GET", "/history/" + backend)
        if not isinstance(history, dict):
            raise ValueError("分段历史响应无效")
        record = history.get(backend)
        if record:
            status = record.get("status", {})
            if status.get("status_str") == "error":
                with service.lock:
                    job = service.get_job(identifier)
                    job["segments"][job["current_index"]]["status"] = "failed"
                    job.update(status="failed", error="本段生成失败，成功片段保留，可继续重试")
                    self.cleanup(job)
                    service._save(job)
                return False
            if not status.get("completed"):
                return False
            try:
                outputs = record.get("outputs", {})
                tag = f"s{segment['index']}_a{segment['attempt']}_"
                relative = self._validate_output_item(
                    outputs.get("92", {}).get("images"),
                    identifier,
                    "result_" + tag,
                    ".mp4",
                    "本段缺少唯一视频输出",
                )
                tail_relative = None
                if not is_last:
                    tail_relative = self._validate_output_item(
                        outputs.get("save_tail", {}).get("images"),
                        identifier,
                        "tail_" + tag,
                        ".png",
                        "本段缺少唯一衔接尾帧",
                    )
                    tail_path = service._path({"kind": "output", "path": tail_relative})
                    with Image.open(tail_path) as picture:
                        picture.verify()
                with service.lock:
                    job = service.get_job(identifier)
                    segment = job["segments"][job["current_index"]]
                    file = self.register(job, relative, frames=segment["frames"], audio=False)
                    segment.update(status="completed", file_id=file["id"], video_path=relative)
                    if tail_relative is not None:
                        segment["tail_path"] = tail_relative
                    self.prepared_path(job, segment).unlink(missing_ok=True)
                    job.update(status="running", error=None)
                    service._save(job)
            except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
                with service.lock:
                    job = service.get_job(identifier)
                    job["segments"][job["current_index"]]["status"] = "failed"
                    job.update(status="failed", error=f"本段结果无效，成功片段保留：{exc}")
                    self.cleanup(job)
                    service._save(job)
                return False
            return True
        queue = service.gateway.request("GET", "/queue")
        ids = service._queue_job_ids(queue)
        with service.lock:
            job = service.get_job(identifier)
            if backend in ids:
                state = (
                    "running"
                    if any(row[1] == backend for row in queue["queue_running"])
                    else "queued"
                )
                job.update(status=state, error=None)
                job["segments"][job["current_index"]]["status"] = state
            elif job["hidden"]:
                job.update(
                    status="failed", error="作业已删除，后端历史与完整队列均无原任务，已退役"
                )
                self.cleanup(job)
            else:
                job.update(status="unknown", error="后端暂时查不到本段任务，未自动重发")
            service._save(job)
        return False

    def _finish(self, identifier):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            paths = [
                service._path({"kind": "output", "path": segment["video_path"]})
                for segment in job["segments"]
            ]
            source = service.file_path(job["target_id"])
            relative = f"{identifier}/result_final_{uuid4().hex}.mp4"
            destination = service._path({"kind": "output", "path": relative})
        if service.remote is not None:
            assemble_id = str(uuid4())
            source_sha = service.remote.ensure_blob(source)
            seg_entries = [
                {"sha256": service.remote.ensure_blob(p), "filename": p.name} for p in paths
            ]
            assembled = service.remote.assemble_segmented(
                assemble_id,
                segments=seg_entries,
                source_sha256=source_sha,
                source_name=source.name,
                video_frames=job["video_frames"],
                has_audio=job["video_has_audio"],
            )
            artifact = next(
                (a for a in assembled.get("artifacts", []) if a.get("role") == "output"),
                None,
            )
            if not artifact:
                raise ValueError("远端分段合成未返回视频产物")
            service.remote.download_artifact(
                assemble_id, artifact["name"], artifact["sha256"], destination
            )
            with suppress(Exception):
                service.remote.delete_job(assemble_id)
        else:
            SegmentedMotionTransferMedia.assemble(
                paths, source, destination, job["video_frames"], job["video_has_audio"]
            )
        with service.lock:
            job = service.get_job(identifier)
            file = self.register(
                job, relative, frames=job["video_frames"], audio=job["video_has_audio"]
            )
            job.update(status="completed", error=None, final_id=file["id"])
            self.cleanup(job)
            service._save(job)

    def refresh(self, snapshot):
        service = self.service
        identifier = snapshot["id"]
        with service.lock:
            job = service.get_job(identifier)
            if job["status"] not in service.ACTIVE or identifier in service.sending:
                return
            service.sending.add(identifier)
        try:
            segment = job["segments"][job["current_index"]]
            if (
                segment.get("backend_id")
                and segment["status"] != "completed"
                and not self._poll(identifier)
            ):
                return
            with service.lock:
                job = service.get_job(identifier)
                if job.get("stop_requested") or job["hidden"]:
                    job.update(status="failed", error="已停止后续分段，已完成片段保留")
                    self.cleanup(job)
                    service._save(job)
                    return
                pending = next(
                    (row for row in job["segments"] if row["status"] != "completed"), None
                )
                if pending is not None:
                    if (
                        service.remote.queue_status()["job_ids"]
                        if service.remote is not None
                        else service._queue_job_ids(service.gateway.request("GET", "/queue"))
                    ):
                        return
                    job["current_index"] = pending["index"]
                    service._save(job)
            if pending is None:
                self._finish(identifier)
            else:
                self._start(identifier)
        except (
            httpx.HTTPError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            subprocess.SubprocessError,
        ) as exc:
            with service.lock:
                job = service.get_job(identifier)
                segment = job["segments"][job["current_index"]]
                if segment.get("backend_id") and segment["status"] != "completed":
                    job["error"] = f"暂时无法核对本段，原任务与成功片段保留：{exc}"
                else:
                    job.update(status="failed", error=f"分段准备或合成失败，成功片段保留：{exc}")
                    self.cleanup(job)
                service._save(job)
        finally:
            with service.lock:
                service.sending.discard(identifier)

    def action(self, identifier, action):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            if not self.is_job(job) or job["hidden"]:
                raise ValueError("找不到可操作的分段动作迁移任务")
            if action == "stop":
                if job["status"] not in service.ACTIVE:
                    raise ValueError("当前任务没有待停止的分段")
                job["stop_requested"] = True
                service._save(job)
                return service.get_job(identifier)
            if action != "resume" or job["status"] != "failed" or identifier in service.sending:
                raise ValueError("请先核对当前任务状态，不能重复发送")
        with service.gpu.operation("resume"):
            service.require_motion_transfer()
            service.prepare_gpu_task(job, continuing=True)
            with service.lock:
                job = service.get_job(identifier)
                if job["status"] != "failed" or job["hidden"] or identifier in service.sending:
                    raise ValueError("当前任务不能继续")
                if any(other["id"] != identifier for other in service.active_jobs()) or (
                    service.remote.queue_status()["job_ids"]
                    if service.remote is not None
                    else service._queue_job_ids(service.gateway.request("GET", "/queue"))
                ):
                    raise ValueError("已有其他生成任务，请等待完成")
                self.cleanup(job)
                if job.get("prepared_cleanup_error"):
                    service._save(job)
                    raise ValueError(job["prepared_cleanup_error"])
                pending = next(
                    (row for row in job["segments"] if row["status"] != "completed"), None
                )
                if pending is not None:
                    if pending["index"] > 0:
                        previous = job["segments"][pending["index"] - 1]
                        if (
                            previous["status"] != "completed"
                            or not previous.get("tail_path")
                            or not service._path(
                                {"kind": "output", "path": previous["tail_path"]}
                            ).is_file()
                        ):
                            raise ValueError("前段衔接帧不可用，当前分段无法继续")
                    pending.update(status="pending", attempt=pending["attempt"] + 1)
                    pending.pop("backend_id", None)
                    pending.pop("prepared_video", None)
                    job["current_index"] = pending["index"]
                job.update(
                    status="submitting",
                    stop_requested=False,
                    error=None,
                    revision=job["revision"] + 1,
                )
                service._save(job)
            self.refresh(job)
        return service.get_job(identifier)
