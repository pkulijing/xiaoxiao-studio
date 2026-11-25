"""通话诊断独立于实时状态保存，删除对话后拒绝迟到事件。"""

import json
import re
import sqlite3


class VoiceDiagnostics:
    RETENTION_DAYS = 30
    MAX_REQUEST_BYTES = 4 * 1024 * 1024
    MAX_TOTAL_BYTES = 512 * 1024 * 1024
    PRIVATE_KEYS = {
        "authorization",
        "proxyauthorization",
        "apikey",
        "password",
        "cookie",
        "setcookie",
        "accesstoken",
        "refreshtoken",
        "reasoning",
        "reasoningcontent",
        "reasoningdetails",
        "thinking",
        "signature",
    }

    def __init__(self, service):
        self.service = service
        self._last_pruned = float("-inf")
        self.available = True
        try:
            self._initialize()
        except (sqlite3.Error, OSError):
            self.available = False

    def _initialize(self):
        service = self.service
        with service.lock:
            service.db.executescript("""
                CREATE TABLE IF NOT EXISTS voice_diagnostic_requests (
                    job_id TEXT NOT NULL, turn_id TEXT NOT NULL, request_id TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'recording', bytes INTEGER NOT NULL DEFAULT 0,
                    sequence INTEGER NOT NULL DEFAULT 0, truncated INTEGER NOT NULL DEFAULT 0,
                    cleaned INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(job_id,turn_id,request_id)
                );
                CREATE TABLE IF NOT EXISTS voice_diagnostic_events (
                    job_id TEXT NOT NULL, turn_id TEXT NOT NULL, request_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(job_id,turn_id,request_id,sequence)
                );
                CREATE INDEX IF NOT EXISTS voice_diagnostic_age
                ON voice_diagnostic_requests(updated_at);
            """)
            service.db.commit()
        self.prune()

    def _job(self, job_id, *, writing=False):
        job = self.service.get_job(job_id)
        if (
            job.get("workflow") != "voice_chat"
            or job.get("hidden")
            or job.get("delete_outputs_pending")
            or (job.get("status") == "deleted" and (writing or not job.get("cleanup_requested")))
        ):
            raise KeyError("通话不存在或已删除")
        return job

    @classmethod
    def _clean(cls, value):
        if isinstance(value, dict):
            return {
                key: cls._clean(item)
                for key, item in value.items()
                if re.sub(r"[^a-z]", "", key.lower()) not in cls.PRIVATE_KEYS
                and not re.sub(r"[^a-z]", "", key.lower()).endswith("apikey")
            }
        if isinstance(value, list):
            return [cls._clean(item) for item in value]
        if isinstance(value, str):
            value = re.sub(
                r"(?i)(?:authorization\s*[:=]\s*)?(?:bearer|basic)\s+[^\s,;]+", "[REDACTED]", value
            )
            value = re.sub(
                r"(?i)(?:api[_-]?key|access[_-]?token|password)\s*[:=]\s*[^\s,;]+",
                "[REDACTED]",
                value,
            )
            return re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", value)
        return value

    def record(self, job_id, turn_id, event):
        """采集故障不得中断通话；False 由控制器展示采集缺失。"""
        if not self.available:
            return False
        with self.service.lock:
            db = self.service.db
            try:
                db.execute("SAVEPOINT voice_diagnostic_record")
                success = self._record(job_id, turn_id, event)
                if not success:
                    db.execute("ROLLBACK TO voice_diagnostic_record")
                db.execute("RELEASE voice_diagnostic_record")
                return success
            except sqlite3.Error:
                try:
                    db.execute("ROLLBACK TO voice_diagnostic_record")
                    db.execute("RELEASE voice_diagnostic_record")
                except sqlite3.Error:
                    pass
                return False

    def _record(self, job_id, turn_id, event):
        try:
            with self.service.lock:
                self._job(job_id, writing=True)
                event = self._clean(event)
                request_id = event["request_id"]
                if (
                    not isinstance(request_id, str)
                    or not request_id
                    or not isinstance(turn_id, str)
                ):
                    return False
                # 先验证可序列化，避免坏事件留下半条请求。
                json.dumps(event, ensure_ascii=False)
                now = self.service.config.clock()
                db = self.service.db
                key = (job_id, turn_id, request_id)
                db.execute(
                    "INSERT OR IGNORE INTO voice_diagnostic_requests"
                    "(job_id,turn_id,request_id,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (*key, now, now),
                )
                row = db.execute(
                    "SELECT * FROM voice_diagnostic_requests WHERE job_id=? AND turn_id=? AND request_id=?",
                    key,
                ).fetchone()
                if row["cleaned"]:
                    return True
                sequence = row["sequence"] + 1
                event.update(sequence=sequence, received_at=now)
                body = json.dumps(event, ensure_ascii=False)
                size = len(body.encode())
                total = self.prune(reserve=size, protected=key, commit=False)
                truncated = (
                    row["truncated"]
                    or row["bytes"] + size > self.MAX_REQUEST_BYTES
                    or total + size > self.MAX_TOTAL_BYTES
                )
                status = row["status"]
                if event.get("kind") == "end":
                    status = event.get("status", "complete")
                if truncated and event.get("kind") != "end" and status == "recording":
                    status = "truncated"
                if not truncated and not row["cleaned"]:
                    db.execute(
                        "INSERT INTO voice_diagnostic_events VALUES(?,?,?,?,?)",
                        (*key, sequence, body),
                    )
                db.execute(
                    "UPDATE voice_diagnostic_requests SET updated_at=?,sequence=?,status=?,truncated=?,bytes=? "
                    "WHERE job_id=? AND turn_id=? AND request_id=?",
                    (
                        now,
                        sequence,
                        status,
                        bool(truncated),
                        row["bytes"] + (0 if truncated else size),
                        *key,
                    ),
                )
                return True
        except (sqlite3.Error, KeyError, ValueError, TypeError, OSError):
            return False

    def _clear(self, key):
        db = self.service.db
        db.execute(
            "DELETE FROM voice_diagnostic_events WHERE job_id=? AND turn_id=? AND request_id=?", key
        )
        db.execute(
            "UPDATE voice_diagnostic_requests SET cleaned=1,status='cleaned',bytes=0 "
            "WHERE job_id=? AND turn_id=? AND request_id=?",
            key,
        )

    def prune(self, *, reserve=0, protected=None, commit=True):
        with self.service.lock:
            db = self.service.db
            now = self.service.config.clock()
            cutoff = now - self.RETENTION_DAYS * 86400
            total = db.execute(
                "SELECT COALESCE(sum(bytes),0) FROM voice_diagnostic_requests"
            ).fetchone()[0]
            # 连续流片段只做容量求和，每分钟或容量不足时才扫描清理候选。
            if reserve and now - self._last_pruned < 60 and total + reserve <= self.MAX_TOTAL_BYTES:
                return total
            rows = db.execute(
                "SELECT r.*,j.status AS job_status FROM voice_diagnostic_requests r "
                "LEFT JOIN jobs j ON j.id=r.job_id WHERE r.cleaned=0 ORDER BY r.updated_at"
            ).fetchall()
            for row in rows:
                key = (row["job_id"], row["turn_id"], row["request_id"])
                in_flight = row["job_status"] in self.service.ACTIVE and row["status"] in {
                    "recording",
                    "truncated",
                }
                if in_flight or key == protected:
                    continue
                if row["updated_at"] < cutoff or total + reserve > self.MAX_TOTAL_BYTES:
                    self._clear((row["job_id"], row["turn_id"], row["request_id"]))
                    total -= row["bytes"]
            if commit:
                db.commit()
            self._last_pruned = now
            return total

    def delete(self, job_id):
        """删除失败传播到任务删除流程，以便明确报错并重试。"""
        with self.service.lock:
            self.service.db.execute("DELETE FROM voice_diagnostic_events WHERE job_id=?", (job_id,))
            self.service.db.execute(
                "DELETE FROM voice_diagnostic_requests WHERE job_id=?", (job_id,)
            )
            self.service.db.commit()

    def read(self, job_id, turn_id=None):
        with self.service.lock:
            self._job(job_id)
            if not self.available:
                raise OSError("调用诊断存储不可用")
            self.prune()
            turns = {}
            rows = self.service.db.execute(
                "SELECT * FROM voice_diagnostic_requests WHERE job_id=? "
                + ("AND turn_id=? " if turn_id is not None else "")
                + "ORDER BY created_at,rowid",
                (job_id, turn_id) if turn_id is not None else (job_id,),
            ).fetchall()
            for row in rows:
                events = self.service.db.execute(
                    "SELECT body FROM voice_diagnostic_events WHERE job_id=? AND turn_id=? AND request_id=? ORDER BY sequence",
                    (job_id, row["turn_id"], row["request_id"]),
                ).fetchall()
                turns.setdefault(row["turn_id"], {"turn_id": row["turn_id"], "requests": []})[
                    "requests"
                ].append(
                    {
                        "request_id": row["request_id"],
                        "status": row["status"],
                        "truncated": bool(row["truncated"]),
                        "cleaned": bool(row["cleaned"]),
                        "events": [json.loads(event["body"]) for event in events],
                    }
                )
            return {"turns": list(turns.values()), "retention_days": self.RETENTION_DAYS}
