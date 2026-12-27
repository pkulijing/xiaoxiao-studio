"""用户可见结果名；物理路径与文件引用始终保持稳定。"""

import hashlib
import json
import logging
import re
import threading
from pathlib import PurePosixPath

from minimax.chat_history import llm_values
from minimax.llm_text import LlmTextSource


class ResultNames:
    def __init__(self, service):
        self.service = service
        self.source_factory = lambda: LlmTextSource(
            llm_values(service.config.repo_root, env_file=service.config.env_file)
        )
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        service.db.executescript("""
            CREATE TABLE IF NOT EXISTS result_name_counters (
                family TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS result_titles (
                id TEXT PRIMARY KEY, prompt TEXT NOT NULL, state TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS result_names (
                file_id TEXT PRIMARY KEY, family TEXT NOT NULL, number INTEGER NOT NULL,
                stage TEXT NOT NULL, title_key TEXT,
                UNIQUE(family, number));
            CREATE INDEX IF NOT EXISTS result_names_title ON result_names(title_key);
            CREATE INDEX IF NOT EXISTS result_titles_state ON result_titles(state);
            UPDATE result_titles SET state='pending' WHERE state='running';
        """)
        self.backfill()

    @staticmethod
    def clean_title(value):
        if not isinstance(value, str):
            return ""
        value = value.strip().strip("\"'“”‘’`").strip()
        if (
            not value
            or len(value) > 32
            or "\n" in value
            or "\r" in value
            or value.startswith(".")
            or re.search(r"\.(png|jpe?g|webp|mp4|wav|flac|mp3)$", value, re.I)
        ):
            return ""
        title = "".join(char for char in value if char.isalnum() or char in " -").strip()
        return title if 1 <= len(title) <= 24 and any(c.isalnum() for c in title) else ""

    @staticmethod
    def context(job, filename, media_type):
        workflow = job.get("workflow")
        media = {"image": "图片", "video": "视频", "audio": "音频"}.get(
            media_type.split("/")[0], "文件"
        )
        label = {
            "moss": "MOSS生图",
            "h3_image": "H3生图",
            "z_image": "Z-Image生图",
            "qwen": "千问换头",
            "i2v": "H3图生视频",
            "video_head_swap": "H3换头",
            "video_motion_transfer": "动作迁移",
            "long_video": "H3长视频",
            "live_avatar": "SoulX持续口播",
            "avatar_chat": "SoulX数字人对话",
            "music": "ACE-Step音乐",
        }.get(workflow, "生成")
        if workflow == "music":
            label = {
                "ace": "ACE-Step音乐",
                "minimax3": "MiniMaxMusic3音乐",
                "yue2": "YuE2音乐",
                "heartmula3": "HeartMuLa音乐",
            }.get(job.get("music_engine", "ace"), "音乐")
        if workflow == "qwen":
            label = {"qwen": "千问换头", "moss": "MOSS图片换头", "h3_image": "H3图片换头"}.get(
                job.get("edit_model", "qwen"), "图片换头"
            )
        if workflow == "i2i":
            label = {"moss": "MOSS编辑", "h3_image": "H3编辑", "qwen": "千问编辑"}.get(
                job.get("edit_model", "qwen"), "图片编辑"
            )
        if workflow == "lip_sync":
            label = "H3口播" if job.get("lip_sync_model") == "h3" else "SoulX口播"
        if workflow in {"tts", "voice_convert"}:
            model = {
                "ming3": "Ming3",
                "breeze2": "Breeze2",
                "voxcpm2": "VoxCPM2",
                "meanvc2": "MeanVC2",
                "morpheus": "mOrpheus",
            }.get(job.get("audio_model"), "")
            label = model + ("换声" if workflow == "voice_convert" else "语音合成")
        prompt, stage = job.get("prompt") or "", ""
        if workflow == "tts" and job.get("audio_model") == "morpheus":
            # 该模型的交付契约为全本地；不把台词送入远端语义命名队列。
            prompt = ""
        if workflow in {"voice_chat", "avatar_chat"}:
            prompt = ""
            if media == "图片" and workflow == "voice_chat":
                label = "千问角色编辑"
                for task in job.get("image_tasks", []):
                    if f"result_image_{task['id']}." in filename:
                        prompt = task.get("prompt") or ""
                        break
            else:
                if workflow == "voice_chat":
                    label = "Breeze2语音通话"
                for index, turn in enumerate(job.get("chat_turns", [])):
                    if turn["id"] in filename:
                        prompt = turn.get("user") or turn.get("reply") or ""
                        stage = f"第{index + 1:02}轮"
                        chunk = re.search(r"_(\d{4})\.", filename)
                        if chunk:
                            stage += f"片段{int(chunk[1]) + 1:03}"
                        break
        if workflow == "long_video":
            segment = re.search(r"result_s(\d+)_a(\d+)", filename)
            if segment:
                index, attempt = int(segment[1]), int(segment[2])
                segments = job.get("segments", [])
                prompt = segments[index].get("prompt", "") if index < len(segments) else ""
                stage = f"分段{index + 1:02}" + (f"重做{attempt:02}" if attempt else "")
        if workflow == "live_avatar":
            chunk = re.search(r"result_chunk_(\d+)", filename)
            if chunk:
                stage = f"片段{int(chunk[1]) + 1:03}"
        if workflow in {"long_video", "live_avatar"} and "result_final" in filename:
            stage = "成片"
        # 未知工作流的展示仍可用，但不拿猜测的语义请求外部命名。
        return f"{media}_{label}", prompt.strip()[:1200], stage

    def _job(self, row):
        db = self.service.db
        parent = PurePosixPath(row["path"]).parts[0]
        record = db.execute("SELECT body FROM jobs WHERE id=?", (parent,)).fetchone()
        if record is None:
            record = db.execute(
                "SELECT body FROM refs JOIN jobs ON jobs.id=refs.job "
                "WHERE refs.file=? AND role='outputs' ORDER BY jobs.rowid LIMIT 1",
                (row["id"],),
            ).fetchone()
        return json.loads(record["body"]) if record else {}

    @staticmethod
    def _name(row, title, path):
        parts = [row["family"], title, row["stage"], f"{row['number']:03}"]
        return "_".join(part for part in parts if part) + PurePosixPath(path).suffix

    def ensure(self, row):
        if row["kind"] != "output" or row["deleted"]:
            return
        service = self.service
        with service.lock:
            db = service.db
            if db.execute("SELECT 1 FROM result_names WHERE file_id=?", (row["id"],)).fetchone():
                return
            job = self._job(row)
            family, prompt, stage = self.context(
                job, PurePosixPath(row["path"]).name, row["media_type"]
            )
            title_key, title = None, ""
            if prompt:
                title_key = hashlib.sha256((job.get("id", "") + "\n" + prompt).encode()).hexdigest()
                db.execute(
                    "INSERT OR IGNORE INTO result_titles(id,prompt,state) VALUES(?,?,'pending')",
                    (title_key, prompt),
                )
                title = db.execute(
                    "SELECT title FROM result_titles WHERE id=?", (title_key,)
                ).fetchone()[0]
            number = db.execute(
                "INSERT INTO result_name_counters VALUES(?,1) "
                "ON CONFLICT(family) DO UPDATE SET value=value+1 RETURNING value",
                (family,),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO result_names VALUES(?,?,?,?,?)",
                (row["id"], family, number, stage, title_key),
            )
            name = self._name(
                {"family": family, "stage": stage, "number": number}, title, row["path"]
            )
            db.execute("UPDATE files SET name=? WHERE id=?", (name, row["id"]))
            db.commit()
            self.wake.set()

    def backfill(self):
        with self.service.lock:
            rows = self.service.db.execute(
                "SELECT files.* FROM files LEFT JOIN result_names ON file_id=files.id "
                "WHERE kind='output' AND deleted=0 AND file_id IS NULL ORDER BY files.rowid"
            ).fetchall()
            for row in rows:
                self.ensure(dict(row))

    def status(self, origin="all"):
        self.service.origins.validate(origin, allow_all=True)
        with self.service.lock:
            counts = {"total": 0, "titled": 0, "pending": 0, "fallback": 0, "without_prompt": 0}
            for row in self.service.db.execute(
                "SELECT titles.state, COUNT(*) AS count FROM result_names AS names "
                "JOIN files ON files.id=names.file_id "
                "LEFT JOIN result_titles AS titles ON titles.id=names.title_key "
                "WHERE files.deleted=0"
                + (" AND files.origin=?" if origin != "all" else "")
                + " GROUP BY titles.state",
                (origin,) if origin != "all" else (),
            ):
                count = row["count"]
                counts["total"] += count
                key = {
                    "done": "titled",
                    "pending": "pending",
                    "running": "pending",
                    "fallback": "fallback",
                    None: "without_prompt",
                }[row["state"]]
                counts[key] += count
        try:
            available = self.source_factory().available
        except (ValueError, OSError):
            available = False
        return {**counts, "available": available}

    def retry(self, origin="all"):
        self.service.origins.validate(origin, allow_all=True)
        if not self.status(origin)["available"]:
            raise ValueError("请先配置服务端LLM，现有功能名称可正常使用")
        with self.service.lock:
            self.service.db.execute(
                "UPDATE result_titles SET state='pending' WHERE state='fallback' AND id IN "
                "(SELECT title_key FROM result_names JOIN files ON file_id=files.id WHERE deleted=0"
                + (" AND files.origin=?" if origin != "all" else "")
                + ")",
                (origin,) if origin != "all" else (),
            )
            self.service.db.commit()
        self.wake.set()
        return self.status(origin)

    def process_one(self):
        service = self.service
        with service.lock:
            row = service.db.execute(
                "SELECT * FROM result_titles WHERE state='pending' AND EXISTS ("
                "SELECT 1 FROM result_names JOIN files ON files.id=result_names.file_id "
                "WHERE result_names.title_key=result_titles.id AND files.deleted=0"
                ") ORDER BY rowid LIMIT 1"
            ).fetchone()
            if row is None or self.stopped.is_set():
                return False
            service.db.execute("UPDATE result_titles SET state='running' WHERE id=?", (row["id"],))
            service.db.commit()

        def check():
            if self.stopped.is_set():
                raise InterruptedError("结果命名已停止")

        title, state = "", "fallback"
        try:
            source = self.source_factory()
            if source.available:
                title = self.clean_title(source.result_title(row["prompt"], check=check))
                if title:
                    state = "done"
            check()
        except InterruptedError:
            state, title = "pending", ""
        except Exception:
            # 不记录供应商错误原文：正文、URL或凭据都可能被SDK带入异常。
            pass
        with service.lock:
            service.db.execute(
                "UPDATE result_titles SET state=?,title=? WHERE id=?", (state, title, row["id"])
            )
            if title:
                files = service.db.execute(
                    "SELECT names.*,files.path FROM result_names AS names JOIN files ON files.id=names.file_id "
                    "WHERE title_key=? AND files.deleted=0",
                    (row["id"],),
                ).fetchall()
                for file in files:
                    service.db.execute(
                        "UPDATE files SET name=? WHERE id=?",
                        (self._name(file, title, file["path"]), file["file_id"]),
                    )
            service.db.commit()
        return state != "pending"

    def _run(self):
        while not self.stopped.is_set():
            self.wake.clear()
            try:
                if self.process_one():
                    continue
            except Exception:
                logging.getLogger(__name__).warning("结果命名后台暂时不可用，功能名称已保留")
                self.wake.wait(5)
                continue
            if not self.stopped.is_set():
                self.wake.wait()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="result-names", daemon=True)
            self.thread.start()

    def close(self):
        self.stopped.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=7)
            if self.thread.is_alive():
                raise RuntimeError("结果命名尚未停止，保留数据库等待资源回收")
