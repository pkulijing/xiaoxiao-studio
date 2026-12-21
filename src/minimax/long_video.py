"""持久化分镜任务；单段计算复用既有 ComfyUI 原生 H3 图。"""

import re
import secrets
import subprocess
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
from PIL import Image

from minimax.gpu_coordinator import GpuBusyError, gpu_operation
from minimax.media_probe import MediaProbe
from minimax.mobile_workflows import MobileWorkflows
from minimax.video_models import video_options


class LongVideo:
    def __init__(self, service):
        self.service = service

    @property
    def busy(self):
        return any(job["workflow"] == "long_video" for job in self.service.active_jobs())

    @staticmethod
    def validate(payload):
        segments = payload.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= 30:
            raise ValueError("请填写 1–30 段分镜，总时长不超过 300 秒")
        result = []
        for index, segment in enumerate(segments):
            if not isinstance(segment, dict):
                raise ValueError("分镜格式无效")
            text, seconds = segment.get("prompt"), segment.get("seconds")
            if not isinstance(text, str) or not text.strip() or len(text) > 2000:
                raise ValueError("每段须填写 1–2000 字描述")
            if type(seconds) is not int or seconds not in (5, 10):
                raise ValueError("每段请选择 5 或 10 秒")
            result.append({"index": index, "prompt": text.strip(), "seconds": seconds})
        mode = payload.get("continuity", "tail")
        if mode not in {"tail", "reference"}:
            raise ValueError("请选择尾帧续接或原图首尾锚定")
        seed = payload.get("seed")
        if seed is None:
            seed = secrets.randbelow(2**32)
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("seed 必须为 0–4294967295 的整数")
        return result, mode, seed

    @gpu_operation
    def submit(self, payload):
        service = self.service
        video_model, video_steps = video_options(
            "long_video",
            video_model=payload.get("video_model", "h3"),
            video_steps=payload.get("video_steps"),
        )
        service.prepare_gpu_task({**payload, "workflow": "long_video"})
        with service.lock:
            job_id = str(UUID(payload["id"]))
            if job_id != payload["id"]:
                raise ValueError("任务 ID 无效")
            try:
                return service.get_job(job_id)
            except KeyError:
                pass
            segments, mode, seed = self.validate(payload)
            if service.active_jobs():
                raise GpuBusyError("已有生成任务，请等待完成或核对状态")
            if (
                service.remote.queue_status()["job_ids"]
                if service.remote is not None
                else service._queue_job_ids(service.gateway.request("GET", "/queue"))
            ):
                raise GpuBusyError("ComfyUI 已有任务，请等待完成")
            picture = service._file(payload.get("target_id"))
            if picture["media_type"] != "image/png":
                raise ValueError("请选择首帧图片")
            service.file_path(picture["id"])
            if video_model == "h3":
                service.lip_sync.require_model("h3")
            for item in segments:
                item.update(status="pending", attempt=0, seed=(seed + item["index"]) % 2**32)
            job = {
                "id": job_id,
                "workflow": "long_video",
                "video_model": video_model,
                "video_steps": video_steps,
                "prompt": "\n".join(item["prompt"] for item in segments),
                "seed": seed,
                "seconds": sum(item["seconds"] for item in segments),
                "target_id": picture["id"],
                "source_size": [picture["width"], picture["height"]],
                "segments": segments,
                "continuity": mode,
                "current_index": 0,
                "revision": 0,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "status": "submitting",
                "error": None,
                "graph": {},
            }
            service.origins.insert_job(job)
            service.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, picture["id"], "inputs"))
            service.db.commit()
            return self.start(job)

    def start(self, job):
        service = self.service
        segment = job["segments"][job["current_index"]]
        picture = service._file(job["target_id"])
        image = f"minimax-mobile/{picture['path']}" + (
            " [output]" if picture["kind"] == "output" else ""
        )
        source_path = service.file_path(job["target_id"])
        if job["continuity"] == "tail" and segment["index"]:
            previous = job["segments"][segment["index"] - 1]
            if previous["status"] != "completed":
                raise ValueError("前段尚未完成，不能续接")
            image = f"minimax-mobile/{previous['tail_path']} [output]"
            source_path = service._path({"kind": "output", "path": previous["tail_path"]})
        index, attempt = segment["index"], segment["attempt"]
        if service.remote is not None:
            backend_id = str(uuid4())
            segment.update(backend_id=backend_id, status="submitting")
            job.update(status="submitting", graph={}, error=None, remote_agent=True)
            service._save(job)
            service.sending.add(job["id"])
            try:
                from minimax.gpu_coordinator import (
                    GpuBusyError,
                    GpuReleaseError,
                    GpuUnavailableError,
                )
                from minimax.mobile_service import MobileRejected

                try:
                    digest = service.remote.ensure_blob(source_path)
                    response = service.remote.submit_job(
                        {
                            "task_id": backend_id,
                            "workflow": "long_video_segment",
                            "params": {
                                "prompt": segment["prompt"],
                                "seed": segment["seed"],
                                "seconds": segment["seconds"],
                                "video_model": job.get("video_model", "h3"),
                                "video_steps": job.get("video_steps"),
                                "continuity": job["continuity"],
                                "source_size": list(job["source_size"]),
                            },
                            "inputs": {
                                "target": {
                                    "sha256": digest,
                                    "filename": source_path.name,
                                    "width": job["source_size"][0],
                                    "height": job["source_size"][1],
                                }
                            },
                        }
                    )
                    segment["status"] = job["status"] = response.get("status", "queued")
                    job["error"] = response.get("error")
                except (GpuBusyError, GpuUnavailableError, GpuReleaseError) as exc:
                    segment["status"] = job["status"] = "failed"
                    job["error"] = str(exc)
                except MobileRejected as exc:
                    segment["status"] = job["status"] = "failed"
                    job["error"] = str(exc)
                except (httpx.HTTPError, OSError, ValueError):
                    segment["status"] = job["status"] = "unknown"
                    job["error"] = "本段提交结果待核对，不会自动重发"
                service._save(job)
                return service.get_job(job["id"])
            finally:
                service.sending.discard(job["id"])
        graph = MobileWorkflows._i2v(
            segment["prompt"],
            segment["seed"],
            image,
            tuple(job["source_size"]),
            segment["seconds"],
            f"minimax-mobile/{job['id']}/result_s{index}_a{attempt}",
            video_model=job.get("video_model", "h3"),
            video_steps=job.get("video_steps"),
        )
        if job["continuity"] == "reference":
            graph["anchor_end"] = {
                "class_type": "MiniMaxH3AddGuide",
                "inputs": {
                    "positive": ["104", 0],
                    "latent": ["104", 1],
                    "vae": ["11", 0],
                    "image": ["resize", 0],
                    "frame_idx": segment["seconds"] * 24 - 1,
                },
            }
            graph["16"]["inputs"]["conditioning"] = ["anchor_end", 0]
        graph["tail"] = {
            "class_type": "ImageFromBatch",
            "inputs": {
                "image": ["trim_frames", 0],
                "batch_index": segment["seconds"] * 24 - 1,
                "length": 1,
            },
        }
        graph["save_tail"] = {
            "class_type": "SaveImage",
            "inputs": {
                "images": ["tail", 0],
                "filename_prefix": f"minimax-mobile/{job['id']}/tail_s{index}_a{attempt}",
            },
        }
        segment.update(backend_id=str(uuid4()), status="submitting")
        job.update(status="submitting", graph=graph, error=None)
        # 发送前持久化单段 ID；网络响应丢失或重启后只核对这个 ID。
        service._save(job)
        service.sending.add(job["id"])
        try:
            from minimax.mobile_service import MobileRejected

            try:
                response = service.gateway.request(
                    "POST", "/prompt", {"prompt_id": segment["backend_id"], "prompt": graph}
                )
                if (
                    response.get("prompt_id") != segment["backend_id"]
                    or response.get("node_errors")
                    or response.get("error")
                ):
                    raise ValueError("ComfyUI 未确认本段任务")
                segment["status"] = job["status"] = "queued"
            except MobileRejected as exc:
                segment["status"] = job["status"] = "failed"
                job["error"] = str(exc)
            except (httpx.HTTPError, OSError, ValueError):
                segment["status"] = job["status"] = "unknown"
                job["error"] = "本段提交结果待核对，不会自动重发"
            service._save(job)
            return service.get_job(job["id"])
        finally:
            service.sending.discard(job["id"])

    def _output(self, job, item, prefix, suffix):
        if not isinstance(item, list) or len(item) != 1:
            raise ValueError("本段缺少唯一视频或尾帧")
        value = item[0]
        filename = value.get("filename", "")
        if (
            value.get("type") != "output"
            or value.get("subfolder") != f"minimax-mobile/{job['id']}"
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", filename)
            or not filename.startswith(prefix)
            or not filename.endswith(suffix)
        ):
            raise ValueError("分段结果不属于本任务")
        relative = f"{job['id']}/{filename}"
        return relative, self.service._path({"kind": "output", "path": relative})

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
        width, height, duration = MediaProbe.video(path, min_duration=0.001, max_duration=300.05)
        if seconds is None or abs(duration - seconds) > 1 / 24:
            raise ValueError("分段或合成视频时长不符")
        scale = min(1.0, 1024 / max(job["source_size"]))
        expected = tuple(
            max(32, ((round(side * scale) + 16) // 32) * 32) for side in job["source_size"]
        )
        if (width, height) != expected:
            raise ValueError("分段视频画幅不符")
        service.db.execute(
            "UPDATE files SET width=?,height=?,duration=? WHERE id=?",
            (width, height, duration, file["id"]),
        )
        service.db.commit()
        return service._public_file(service._file(file["id"]))

    @staticmethod
    def assemble(paths, output):
        # 分段 AAC 解码可能含尾部填充。分别裁到画面时钟，避免逐段累积静音和漂移。
        durations = [
            MediaProbe.video(path, min_duration=0.001, max_duration=10.05)[2] for path in paths
        ]
        filters = [
            f"[{index + 1}:a:0]atrim=duration={duration:.9f},asetpts=PTS-STARTPTS[a{index}]"
            for index, duration in enumerate(durations)
        ]
        filters.append(
            "".join(f"[a{index}]" for index in range(len(paths)))
            + f"concat=n={len(paths)}:v=0:a=1[audio]"
        )
        manifest = output.with_suffix(".txt")
        manifest.write_text("".join(f"file '{path.name}'\n" for path in paths))
        staged = output.with_suffix(".staged.mp4")
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(manifest),
                    *[argument for path in paths for argument in ("-i", str(path))],
                    "-filter_complex",
                    ";".join(filters),
                    "-map",
                    "0:v:0",
                    "-map",
                    "[audio]",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-t",
                    f"{sum(durations):.9f}",
                    "-movflags",
                    "+faststart",
                    str(staged),
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            staged.replace(output)
        finally:
            manifest.unlink(missing_ok=True)
            staged.unlink(missing_ok=True)

    def finish(self, job):
        service = self.service
        paths = [
            service._path({"kind": "output", "path": row["video_path"]}) for row in job["segments"]
        ]
        name = f"{job['id']}/result_final_{uuid4().hex}.mp4"
        destination = service._path({"kind": "output", "path": name})
        self.assemble(paths, destination)
        file = self.register(job, name, job["seconds"])
        job.update(status="completed", error=None, final_id=file["id"])

    def refresh(self, snapshot):
        try:
            return self._refresh(snapshot)
        except (
            httpx.HTTPError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            subprocess.SubprocessError,
        ) as exc:
            with self.service.lock:
                job = self.service.get_job(snapshot["id"])
                segment = job["segments"][job["current_index"]]
                if segment["status"] == "completed":
                    job.update(status="failed", error=f"分段已保留，后续编排或合成失败：{exc}")
                else:
                    job["error"] = "暂时无法核对本段，任务与成功片段均保留"
                self.service._save(job)

    def _refresh(self, snapshot):
        service = self.service
        with service.lock:
            job = service.get_job(snapshot["id"])
            if job["id"] in service.sending or job["status"] not in service.ACTIVE:
                return
            segment = job["segments"][job["current_index"]]
            if segment["status"] == "completed":
                if job.get("stop_requested") or job["hidden"]:
                    job.update(status="failed", error="已停止后续分段，已完成片段保留")
                elif all(row["status"] == "completed" for row in job["segments"]):
                    self.finish(job)
                else:
                    if (
                        service.remote.queue_status()["job_ids"]
                        if service.remote is not None
                        else service._queue_job_ids(service.gateway.request("GET", "/queue"))
                    ):
                        return
                    job["current_index"] = next(
                        row["index"] for row in job["segments"] if row["status"] != "completed"
                    )
                    self.start(job)
                    return
                service._save(job)
                return
            backend = segment["backend_id"]
            if service.remote is not None:
                try:
                    remote_job = service.remote.get_job(backend)
                    rstatus = remote_job.get("status")
                    if rstatus in service.ACTIVE and remote_job.get("progress"):
                        service.progress.update(backend, remote_job["progress"])
                    if rstatus == "failed":
                        segment["status"] = job["status"] = "failed"
                        job["error"] = (
                            remote_job.get("error") or "本段生成失败，成功片段保留，可继续重试"
                        )
                    elif rstatus == "completed":
                        artifacts = remote_job.get("artifacts", [])
                        video_item = next((a for a in artifacts if a.get("role") == "output"), None)
                        tail_item = next((a for a in artifacts if a.get("role") == "tail"), None)
                        if not video_item or not tail_item:
                            raise ValueError("本段缺少唯一视频或尾帧")
                        tag = f"s{segment['index']}_a{segment['attempt']}"
                        relative = f"{job['id']}/result_{tag}_{video_item['name']}"
                        tail_relative = f"{job['id']}/tail_{tag}_{tail_item['name']}"
                        video_dest = service._path({"kind": "output", "path": relative})
                        tail_dest = service._path({"kind": "output", "path": tail_relative})
                        service.remote.download_artifact(
                            backend, video_item["name"], video_item["sha256"], video_dest
                        )
                        service.remote.download_artifact(
                            backend, tail_item["name"], tail_item["sha256"], tail_dest
                        )
                        with Image.open(tail_dest) as picture:
                            picture.verify()
                        file = self.register(job, relative, segment["seconds"])
                        segment.update(
                            status="completed",
                            video_path=relative,
                            tail_path=tail_relative,
                            file_id=file["id"],
                        )
                        job["status"] = "running"
                        service._save(job)
                        from contextlib import suppress

                        with suppress(Exception):
                            service.remote.delete_job(backend)
                        return self.refresh(job)
                    elif rstatus in {"queued", "running"}:
                        segment["status"] = job["status"] = rstatus
                        job["error"] = None
                    elif rstatus == "unknown":
                        if job["hidden"] and job["status"] == "unknown":
                            segment["status"] = job["status"] = "failed"
                            job["error"] = "作业已删除，算力节点无原任务，已退役并释放引用"
                        else:
                            segment["status"] = job["status"] = "unknown"
                            job["error"] = "算力节点暂时查不到本段任务，未自动重发"
                except (httpx.HTTPError, OSError) as exc:
                    job["error"] = f"暂时无法核对本段，任务与成功片段均保留：{exc}"
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    IndexError,
                    subprocess.SubprocessError,
                ) as exc:
                    segment["status"] = job["status"] = "failed"
                    job["error"] = f"本段结果或合成失败：{exc}"
                service._save(job)
                return
            try:
                history = service.gateway.request("GET", "/history/" + backend)
                record = history.get(backend)
                if record:
                    status = record.get("status", {})
                    if status.get("status_str") == "error":
                        segment["status"] = job["status"] = "failed"
                        job["error"] = "本段生成失败，成功片段保留，可继续重试"
                    elif status.get("completed"):
                        outputs = record.get("outputs", {})
                        prefix = f"s{segment['index']}_a{segment['attempt']}_"
                        relative, _ = self._output(
                            job, outputs.get("92", {}).get("images"), "result_" + prefix, ".mp4"
                        )
                        tail_relative, tail = self._output(
                            job,
                            outputs.get("save_tail", {}).get("images"),
                            "tail_" + prefix,
                            ".png",
                        )
                        with Image.open(tail) as picture:
                            picture.verify()
                        file = self.register(job, relative, segment["seconds"])
                        segment.update(
                            status="completed",
                            video_path=relative,
                            tail_path=tail_relative,
                            file_id=file["id"],
                        )
                        job["status"] = "running"
                        service._save(job)
                        # 下一步由同一受锁刷新完成；网络失败时保留 completed 阶段供恢复。
                        return self.refresh(job)
                else:
                    queue = service.gateway.request("GET", "/queue")
                    try:
                        service._queue_job_ids(queue)
                    except ValueError:
                        job["error"] = "队列信息不完整，继续保留原任务，不会自动重发"
                        service._save(job)
                        return
                    if any(item[1] == backend for item in queue["queue_running"]):
                        segment["status"] = job["status"] = "running"
                        job["error"] = None
                    elif any(item[1] == backend for item in queue["queue_pending"]):
                        segment["status"] = job["status"] = "queued"
                        job["error"] = None
                    else:
                        if job["hidden"] and job["status"] == "unknown":
                            segment["status"] = job["status"] = "failed"
                            job["error"] = (
                                "作业已删除，后端历史与完整队列均无原任务，已退役并释放引用"
                            )
                        else:
                            segment["status"] = job["status"] = "unknown"
                            job["error"] = "后端暂时查不到本段任务，未自动重发"
            except (httpx.HTTPError, OSError) as exc:
                if segment["status"] == "completed":
                    job.update(status="failed", error=f"分段已保留，合成失败：{exc}")
                else:
                    job["error"] = "暂时无法核对本段，任务与成功片段均保留"
            except (ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
                segment["status"] = job["status"] = "failed"
                job["error"] = f"本段结果或合成失败：{exc}"
            service._save(job)

    @gpu_operation
    def action(self, job_id, action, index=None):
        service = self.service
        if action in {"resume", "redo"}:
            with service.lock:
                previous = service.get_job(job_id)
                if (
                    previous["workflow"] != "long_video"
                    or previous["hidden"]
                    or previous["status"] not in {"failed", "completed"}
                ):
                    raise ValueError("当前长视频不能继续")
                if action == "redo" and (
                    type(index) is not int or not 0 <= index < len(previous["segments"])
                ):
                    raise ValueError("分段编号无效")
                video_options(
                    "long_video",
                    video_model=previous.get("video_model", "h3"),
                    video_steps=previous.get("video_steps"),
                )
                service.require_video_model(previous.get("video_model", "h3"))
            service.prepare_gpu_task(previous, continuing=True)
        with service.lock:
            job = service.get_job(job_id)
            if job["workflow"] != "long_video" or job["hidden"]:
                raise ValueError("找不到可操作的长视频任务")
            if action == "stop":
                job["stop_requested"] = True
                service._save(job)
                return service.get_job(job_id)
            if job["status"] in service.ACTIVE:
                raise ValueError("请先等待当前任务结束或核实未知提交，不能重复发送")
            if job["status"] not in {"failed", "completed"}:
                raise ValueError("当前任务不能继续")
            if any(other["id"] != job_id for other in service.active_jobs()) or (
                service.remote.queue_status()["job_ids"]
                if service.remote is not None
                else service._queue_job_ids(service.gateway.request("GET", "/queue"))
            ):
                raise ValueError("已有其他任务，请等待完成")
            job["revision"] = job.get("revision", 0) + 1
            if action == "redo":
                if type(index) is not int or not 0 <= index < len(job["segments"]):
                    raise ValueError("分段编号无效")
                affected = (
                    job["segments"][index:]
                    if job["continuity"] == "tail"
                    else [job["segments"][index]]
                )
                used_seeds = {row["seed"] for row in job["segments"]}
                for row in affected:
                    seed = secrets.randbelow(2**32)
                    while seed in used_seeds:
                        seed = (seed + 1) % 2**32
                    used_seeds.add(seed)
                    row.update(status="pending", attempt=row["attempt"] + 1, seed=seed)
                job["current_index"] = index
            elif action == "resume":
                pending = next(
                    (row for row in job["segments"] if row["status"] != "completed"), None
                )
                if pending is None:
                    self.finish(job)
                    service._save(job)
                    return service.get_job(job_id)
                job["current_index"] = pending["index"]
                pending["attempt"] += 1
            else:
                raise ValueError("不支持的长视频操作")
            job["stop_requested"] = False
            return self.start(job)

    def cleanup(self, job):
        if job["status"] in self.service.ACTIVE:
            return
        folder = self.service._path({"kind": "output", "path": job["id"]})
        for path in folder.glob("tail_s*_a*_*.png"):
            self.service._path({"kind": "output", "path": f"{job['id']}/{path.name}"}).unlink(
                missing_ok=True
            )
