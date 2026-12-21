"""网站有限生成任务的持久等待队列，实际执行仍由各运行时负责。"""

import json
import threading
from datetime import UTC, datetime

import httpx

from minimax.gpu_coordinator import GpuBusyError, GpuReleaseError, GpuUnavailableError
from minimax.task_queue_validation import TaskQueueValidation


class QueueCancelled(ValueError):
    """取消先于执行注册完成，禁止发送后端。"""


class TaskQueue:
    def __init__(self, service):
        self.service = service
        self.validation = TaskQueueValidation(service)
        self._dispatch = threading.Lock()
        self._local = threading.local()
        service.db.execute(
            "CREATE TABLE IF NOT EXISTS task_queue (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        service.db.commit()

    def handing_off(self, identifier):
        return getattr(self._local, "identifier", None) == identifier

    def position(self, identifier):
        return self.service.db.execute(
            "SELECT COUNT(*) FROM jobs WHERE status='waiting' AND hidden=0 "
            "AND rowid <= (SELECT rowid FROM jobs WHERE id=?)",
            (identifier,),
        ).fetchone()[0]

    def submit(self, payload):
        service = self.service
        if isinstance(payload.get("id"), str):
            try:
                return service.get_job(payload["id"])
            except KeyError:
                pass
        normalized, inputs = self.validation.validate(payload)
        with service.lock:
            try:
                return service.get_job(normalized["id"])
            except KeyError:
                pass
            statuses = sorted(service.ACTIVE | {"waiting"})
            if (
                service.db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN ("
                    + ",".join("?" * len(statuses))
                    + ")",
                    statuses,
                ).fetchone()[0]
                >= 10
            ):
                raise ValueError("已有 10 个待处理任务，请等待后再生成")
            for identifier in inputs:
                service.file_path(identifier)
            job = {
                key: value
                for key, value in normalized.items()
                if key not in {"segments", "id", "workflow"}
            }
            job.update(
                id=normalized["id"],
                workflow=normalized["workflow"],
                status="waiting",
                created_at=datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                error=None,
                graph={},
                inputs=[],
                outputs=[],
                waiting_reason="等待前面的任务或GPU资源可用后自动开始",
            )
            try:
                service.origins.insert_job(job)
                service.db.execute(
                    "INSERT INTO task_queue VALUES(?,?)",
                    (job["id"], json.dumps(normalized, ensure_ascii=False)),
                )
                for identifier in inputs:
                    service.db.execute(
                        "INSERT INTO refs VALUES(?,?,?)", (job["id"], identifier, "inputs")
                    )
                service.db.commit()
            except Exception:
                service.db.rollback()
                raise
        self.dispatch()
        return service.get_job(job["id"])

    def cancel(self, identifier):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            if job["status"] == "cancelled":
                return job
            if job["status"] != "waiting":
                raise ValueError("只能取消尚未开始的等待任务")
            job.update(status="cancelled", error=None)
            job.pop("waiting_reason", None)
            job.pop("queue_position", None)
            service.db.execute("DELETE FROM task_queue WHERE id=?", (identifier,))
            service._save(job)
            return service.get_job(identifier)

    def register(self, job):
        """在原提交方法持有数据库锁时，用执行记录替换等待占位记录。"""
        service = self.service
        row = service.db.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if row is None or row["status"] != "waiting":
            raise QueueCancelled("任务已取消或已开始，未重复发送")
        service.db.execute(
            "UPDATE jobs SET body=?,status=? WHERE id=?",
            (json.dumps(job, ensure_ascii=False), job["status"], job["id"]),
        )
        service.db.execute("DELETE FROM refs WHERE job=? AND role='inputs'", (job["id"],))
        service.db.execute("DELETE FROM task_queue WHERE id=?", (job["id"],))

    def requeue(self, identifier, payload, reason):
        """Restore a job that was rejected before execution admission (e.g. GPU busy)."""
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            if job["status"] == "cancelled" or job.get("hidden"):
                return
            job.update(status="waiting", error=None, waiting_reason=str(reason))
            job.pop("remote_agent", None)
            service.db.execute(
                "INSERT OR REPLACE INTO task_queue VALUES(?,?)",
                (identifier, json.dumps(payload, ensure_ascii=False)),
            )
            service._save(job)

    def dispatch(self):
        if not self._dispatch.acquire(blocking=False):
            return
        service = self.service
        try:
            # 有界循环，普通ComfyUI任务可依次交给原生队列；独占流水线在下一次prepare阻塞。
            for _ in range(10):
                with service.lock:
                    row = service.db.execute(
                        "SELECT jobs.id,task_queue.payload,jobs.origin FROM jobs "
                        "JOIN task_queue ON task_queue.id=jobs.id "
                        "WHERE jobs.status='waiting' AND jobs.hidden=0 ORDER BY jobs.rowid LIMIT 1"
                    ).fetchone()
                    if row is None:
                        return
                    identifier, payload, origin = (
                        row["id"],
                        json.loads(row["payload"]),
                        row["origin"],
                    )
                self._local.identifier = identifier
                try:
                    # 未确认的旧提交必须先由原状态机核对，不能据空历史放行后续任务。
                    if any(job["status"] == "unknown" for job in service.active_jobs()):
                        raise GpuUnavailableError("前面的任务状态未知，等待核对后自动继续")
                    if service.remote is not None:
                        try:
                            queue = service.remote.queue_status()
                        except (
                            httpx.HTTPError,
                            OSError,
                            ValueError,
                            TypeError,
                            KeyError,
                            GpuUnavailableError,
                        ) as error:
                            raise GpuUnavailableError(
                                "暂时无法核对算力节点队列，等待恢复连接"
                            ) from error
                        workflow = payload.get("workflow")
                        exclusive = workflow in {"long_video", "lip_sync"}
                        if not exclusive and workflow == "video_head_swap":
                            exclusive = service.segmented_head_swap.is_long(payload)
                        elif not exclusive and workflow == "video_motion_transfer":
                            exclusive = service.segmented_motion_transfer.is_long(payload)
                        if exclusive and (
                            queue.get("active_agent_jobs")
                            or queue.get("queue_running")
                            or queue.get("queue_pending")
                        ):
                            raise GpuBusyError("算力节点正在执行其他任务，等待完成后自动开始")
                    elif "comfy" in service.gpu_runtimes(payload):
                        try:
                            service._queue_job_ids(service.gateway.request("GET", "/queue"))
                        except (
                            httpx.HTTPError,
                            OSError,
                            ValueError,
                            TypeError,
                            KeyError,
                        ) as error:
                            raise GpuUnavailableError(
                                "暂时无法核对ComfyUI队列，等待恢复连接"
                            ) from error
                    with service.origins.using(origin):
                        service._submit_now(payload)
                except (GpuBusyError, GpuUnavailableError, GpuReleaseError) as error:
                    with service.lock:
                        self._local.identifier = None
                        job = service.get_job(identifier)
                        if job["status"] == "waiting":
                            job["waiting_reason"] = str(error)
                            service._save(job)
                    return
                except QueueCancelled:
                    pass
                except Exception as error:
                    # 已注册执行的任务由原状态机核对；只有从未发送的占位记录可在这里失败。
                    with service.lock:
                        self._local.identifier = None
                        job = service.get_job(identifier)
                        if job["status"] == "waiting":
                            job.update(status="failed", error=str(error)[:1200])
                            service.db.execute("DELETE FROM task_queue WHERE id=?", (identifier,))
                            service._save(job)
                finally:
                    self._local.identifier = None
        finally:
            self._dispatch.release()
