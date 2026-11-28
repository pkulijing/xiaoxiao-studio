"""个人资源的用途分类；不改变媒体文件和引用生命周期。"""

import json
from contextlib import contextmanager
from contextvars import ContextVar

_current = ContextVar("minimax_origin", default="user")


class Origins:
    def __init__(self, service):
        self.service = service
        for table in ("jobs", "files"):
            columns = {row["name"] for row in service.db.execute(f"PRAGMA table_info({table})")}
            if "origin" not in columns:
                service.db.execute(
                    f"ALTER TABLE {table} ADD COLUMN origin TEXT NOT NULL DEFAULT 'user'"
                )
            service.db.execute(f"CREATE INDEX IF NOT EXISTS {table}_origin ON {table}(origin)")
        service.db.commit()

    @staticmethod
    def validate(origin, *, allow_all=False):
        if not isinstance(origin, str) or origin not in (
            {"user", "development", "all"} if allow_all else {"user", "development"}
        ):
            raise ValueError("任务用途必须是我的或开发测试")
        return origin

    @staticmethod
    def current():
        return _current.get()

    @classmethod
    @contextmanager
    def using(cls, origin):
        token = _current.set(cls.validate(origin))
        try:
            yield
        finally:
            _current.reset(token)

    def job_origin(self, identifier):
        row = self.service.db.execute(
            "SELECT origin FROM jobs WHERE id=?", (identifier,)
        ).fetchone()
        if row is None:
            raise KeyError("找不到任务")
        return row["origin"]

    def insert_job(self, job):
        queue = getattr(self.service, "task_queue", None)
        if queue is not None and queue.handing_off(job["id"]):
            queue.register(job)
            return
        self.service.db.execute(
            "INSERT INTO jobs(id,body,status,origin) VALUES(?,?,?,?)",
            (job["id"], json.dumps(job, ensure_ascii=False), job["status"], self.current()),
        )

    def change(self, kind, ids, origin):
        self.validate(origin)
        if kind not in {"jobs", "files"}:
            raise ValueError("不支持的资源类型")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 100
            or any(not isinstance(i, str) for i in ids)
        ):
            raise ValueError("每次请选择 1 到 100 项")
        results = []
        service = self.service
        with service.lock:
            # 先调整整批任务，再判断共享输出，避免同批移动的任务互相阻挡。
            found = []
            for identifier in dict.fromkeys(ids):
                row = service.db.execute(
                    f"SELECT origin FROM {kind} WHERE id=?", (identifier,)
                ).fetchone()
                if row is None:
                    results.append({"id": identifier, "status": "failed", "error": "找不到记录"})
                    continue
                found.append(identifier)
                service.db.execute(f"UPDATE {kind} SET origin=? WHERE id=?", (origin, identifier))
                results.append({"id": identifier, "status": "changed"})
            if kind == "jobs":
                for identifier in found:
                    service.db.execute(
                        "UPDATE files SET origin=? WHERE id IN "
                        "(SELECT file FROM refs WHERE job=? AND role='outputs') "
                        "AND NOT EXISTS (SELECT 1 FROM refs JOIN jobs ON jobs.id=refs.job "
                        "WHERE refs.file=files.id AND jobs.origin<>?)",
                        (origin, identifier, origin),
                    )
            service.db.commit()
        return {"results": results}
