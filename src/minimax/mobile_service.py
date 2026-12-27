"""手机任务、图片归属与持久恢复。"""

import errno
import hashlib
import io
import json
import logging
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import warnings
import wave
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from dotenv import set_key
from PIL import Image, ImageOps, UnidentifiedImageError

from minimax.audio_transcriber import AudioTranscriber
from minimax.audio_workflow import TTS_MAX_SECONDS
from minimax.avatar_chat import AvatarChat
from minimax.comfy_progress import ComfyProgress
from minimax.gpu_coordinator import gpu_operation
from minimax.head_swap_media import HeadSwapMedia
from minimax.live_avatar import LiveAvatar
from minimax.long_video import LongVideo
from minimax.media_probe import MediaProbe
from minimax.mobile_lip_sync import MobileLipSync
from minimax.mobile_workflows import MobileWorkflows
from minimax.model_services import ModelServices
from minimax.origins import Origins
from minimax.prompt_optimizer import PromptOptimizer
from minimax.quark_drive import QuarkCLI, QuarkLibrary
from minimax.result_names import ResultNames
from minimax.segmented_head_swap import SegmentedHeadSwap
from minimax.segmented_motion_transfer import SegmentedMotionTransfer
from minimax.voice_calls import VoiceCalls
from minimax.voice_diagnostics import VoiceDiagnostics


@dataclass
class MobileConfig:
    repo_root: Path
    comfy_dir: Path
    data_dir: Path
    password: str
    comfy_url: str = "http://127.0.0.1:8188"
    max_bytes: int = 20 * 1024 * 1024
    max_pixels: int = 24_000_000
    frontend_dir: Path | None = None
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]")
    password_file: Path | None = None
    clock: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    quark_cli: Path | None = None
    quark_node: str = "node"
    assets_dir: Path | None = None
    env_file: Path | None = None
    gpu_agent_url: str | None = None
    gpu_agent_token: str | None = None
    proxy_headers: bool = False
    forwarded_allow_ips: str = "127.0.0.1"

    def allows_origin(self, origin: str | None, host_header: str | None) -> bool:
        if not origin:
            return False
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.netloc.lower() == (host_header or "").strip().lower():
            return True
        if self.proxy_headers:
            allowed = {
                item.strip().strip("[]").lower() for item in self.allowed_hosts if item.strip()
            }
            return parsed.hostname.lower() in allowed
        return False


class MobileRejected(ValueError):
    """服务端明确拒绝提交，任务未入队。"""


class MobileGateway:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def request(self, method, path, payload=None):
        with httpx.Client(trust_env=False, timeout=5) as client:
            response = client.request(method, self.url + path, json=payload)
            if 400 <= response.status_code < 500:
                raise MobileRejected(f"ComfyUI 拒绝请求：{response.text[:1200]}")
            response.raise_for_status()
            # ComfyUI 原生 /free 仅返回 HTTP 200 空正文，其余端点仍须提供有效 JSON。
            if (
                method == "POST"
                and path == "/free"
                and response.status_code == 200
                and not response.content
            ):
                return {}
            value = response.json()
            if not isinstance(value, dict) or value.get("error"):
                raise ValueError("ComfyUI 返回错误或无效响应")
            return value


class MobileService:
    MAX_AUDIO_SOURCE_BYTES = 200 * 1024 * 1024

    WORKFLOWS = {
        "moss",
        "h3_image",
        "z_image",
        "sensenova",
        "qwen",
        "i2i",
        "i2v",
        "video_head_swap",
        "video_motion_transfer",
        "tts",
        "voice_convert",
        "voice_chat",
        "avatar_chat",
        "live_avatar",
        "long_video",
        "lip_sync",
        "music",
    }

    ACTIVE = {"submitting", "queued", "running", "unknown"}

    def __init__(self, config: MobileConfig, gateway=None):
        self.config = config
        self.gateway = gateway or MobileGateway(config.comfy_url)
        self.lock = threading.RLock()
        if config.gpu_agent_url:
            from minimax.gpu_agent_client import GpuAgentClient, RemoteProgress

            self.remote = GpuAgentClient(config.gpu_agent_url, config.gpu_agent_token or "")
            self.progress = RemoteProgress(config.gpu_agent_url, config.gpu_agent_token or "")
        else:
            self.remote = None
            self.progress = ComfyProgress(config.comfy_url, clock=config.clock)
        self.sending = set()
        self._prepared_cleanup_pending: set[str] | None = None
        self.config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if config.assets_dir is not None:
            self.roots = {kind: config.assets_dir / kind for kind in ("input", "output")}
        else:
            self.roots = {
                kind: config.comfy_dir / kind / "minimax-mobile" for kind in ("input", "output")
            }
        for root in self.roots.values():
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            if root.is_symlink():
                raise ValueError("图片专用目录不能是符号链接")
        self.db = sqlite3.connect(config.data_dir / "mobile.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, kind TEXT, path TEXT UNIQUE, name TEXT, width INTEGER, height INTEGER, deleted INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS refs (job TEXT, file TEXT, role TEXT, UNIQUE(job,file,role));
            CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, csrf TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS transcripts (file_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, text TEXT NOT NULL);
        """)
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(files)")}
        if "media_type" not in columns:
            self.db.execute(
                "ALTER TABLE files ADD COLUMN media_type TEXT NOT NULL DEFAULT 'image/png'"
            )
        if "duration" not in columns:
            self.db.execute("ALTER TABLE files ADD COLUMN duration REAL")
        for name in ("sample_rate", "channels"):
            if name not in columns:
                self.db.execute(f"ALTER TABLE files ADD COLUMN {name} INTEGER")
        self.origins = Origins(self)
        job_columns = {row["name"] for row in self.db.execute("PRAGMA table_info(jobs)")}
        if "status" not in job_columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN status TEXT")
        if "hidden" not in job_columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
        if "delete_outputs_pending" not in job_columns:
            self.db.execute(
                "ALTER TABLE jobs ADD COLUMN delete_outputs_pending INTEGER NOT NULL DEFAULT 0"
            )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS jobs_pending_outputs "
            "ON jobs(delete_outputs_pending,hidden,status)"
        )
        for row in self.db.execute("SELECT id,body FROM jobs WHERE status IS NULL").fetchall():
            self.db.execute(
                "UPDATE jobs SET status=? WHERE id=?",
                (json.loads(row["body"])["status"], row["id"]),
            )
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status)")
        self.db.execute("CREATE INDEX IF NOT EXISTS refs_file ON refs(file)")
        fingerprint = hashlib.sha256(config.password.encode()).hexdigest()
        previous = self.db.execute("SELECT value FROM settings WHERE key='password'").fetchone()
        if previous is None or previous[0] != fingerprint:
            self.db.execute("DELETE FROM sessions")
            self.db.execute("INSERT OR REPLACE INTO settings VALUES('password',?)", (fingerprint,))
        self.db.commit()
        self.transcriber = AudioTranscriber(config.repo_root)
        self.workflows = MobileWorkflows(config.repo_root)
        self.prune_empty_job_directories()
        self.lip_sync = MobileLipSync(self)
        self.long_video = LongVideo(self)
        self.segmented_head_swap = SegmentedHeadSwap(self)
        self.segmented_motion_transfer = SegmentedMotionTransfer(self)
        self.live_avatar = LiveAvatar(self)
        self.avatar_chat = AvatarChat(self)
        self.voice_diagnostics = VoiceDiagnostics(self)
        self.voice_calls = VoiceCalls(self)
        from minimax.gpu_backends import service_backends
        from minimax.gpu_coordinator import GpuCoordinator

        if self.remote is not None:
            from minimax.gpu_agent_client import RemoteGpuProxy

            self.gpu = RemoteGpuProxy(self.remote)
        else:
            self.gpu = GpuCoordinator(service_backends(self), clock=lambda: config.monotonic())
        self.result_names = ResultNames(self)
        self.prompt_optimizer = PromptOptimizer(self)
        self.model_services = ModelServices(config)
        from minimax.task_queue import TaskQueue

        self.task_queue = TaskQueue(self)
        self.quark = QuarkLibrary(
            config.data_dir / "quark", QuarkCLI(config.quark_cli, config.quark_node)
        )

    def close(self):
        self.model_services.close()
        self.quark.close()
        self.voice_calls.close()
        self.avatar_chat.close()
        self.live_avatar.close()
        self.lip_sync.close()
        self.result_names.close()
        if self.remote is not None:
            self.remote.close()
        self.db.close()

    def _file(self, file_id):
        # 下载端点也会单独读取名称，须和后台命名／资源查询共用连接锁。
        with self.lock:
            row = self.db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
            if row is None:
                raise KeyError("找不到图片")
            return dict(row)

    def _public_file(self, row):
        value = {
            key: bool(row[key]) if key == "deleted" else row[key]
            for key in (
                "id",
                "name",
                "width",
                "height",
                "deleted",
                "media_type",
                "duration",
                "sample_rate",
                "channels",
                "origin",
            )
        }
        with self.lock:
            state = (
                self.db.execute(
                    "SELECT state FROM result_names JOIN result_titles ON title_key=result_titles.id "
                    "WHERE file_id=?",
                    (row["id"],),
                ).fetchone()
                if hasattr(self, "result_names") and row["kind"] == "output" and not row["deleted"]
                else None
            )
        value["name_pending"] = bool(state and state["state"] in {"pending", "running"})
        return value

    def _path(self, row):
        root = self.roots[row["kind"]]
        path = root / row["path"]
        # 删除和读取共用同一守卫；连指向目录内的符号链接也拒绝。
        for part in (path, *path.parents):
            if part.is_symlink():
                raise ValueError("图片路径包含符号链接")
            if part == root:
                break
        if not path.resolve().is_relative_to(root.resolve()) or path == root:
            raise ValueError("图片路径超出专用目录")
        return path

    def file_path(self, file_id):
        with self.lock:
            row = self._file(file_id)
            if row["deleted"]:
                raise KeyError("图片已删除")
            path = self._path(row)
            if not path.is_file():
                raise KeyError("图片文件不存在")
            return path

    def _register(
        self,
        kind,
        relative,
        width,
        height,
        media_type="image/png",
        duration=None,
        sample_rate=None,
        channels=None,
        display_name=None,
        origin=None,
    ):
        file_id = str(uuid4())
        self.db.execute(
            "INSERT OR IGNORE INTO files(id,kind,path,name,width,height,media_type,duration,sample_rate,channels,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                file_id,
                kind,
                relative,
                display_name or Path(relative).name,
                width,
                height,
                media_type,
                duration,
                sample_rate,
                channels,
                self.origins.validate(origin or self.origins.current()),
            ),
        )
        self.db.commit()
        row = self.db.execute(
            "SELECT * FROM files WHERE kind=? AND path=?", (kind, relative)
        ).fetchone()
        if hasattr(self, "result_names"):
            self.result_names.ensure(dict(row))
        return self._public_file(self._file(row["id"]))

    def upload(self, content, filename):
        with self.lock:
            if len(content) > self.config.max_bytes:
                raise ValueError("文件超过 20 MB 上限")
            if Path(filename or "").suffix.lower() in {".wav", ".mp3", ".flac"}:
                return self._upload_audio(content, Path(filename).suffix.lower(), filename)
            if Path(filename or "").suffix.lower() == ".mp4":
                return self._upload_video(content)
            if Path(filename or "").suffix.lower() in {".heic", ".heif"}:
                raise ValueError("请先将 HEIC 转换为 JPEG 或 PNG 再上传")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(io.BytesIO(content)) as source:
                        if source.format not in {"JPEG", "PNG", "WEBP"}:
                            raise ValueError("只支持 JPEG、PNG、WebP 图片")
                        if source.width * source.height > self.config.max_pixels:
                            raise ValueError("图片像素过大，请缩小后再上传")
                        source.load()
                        normalized = ImageOps.exif_transpose(source).convert("RGB")
                        normalized.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            except (
                UnidentifiedImageError,
                OSError,
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
            ) as exc:
                raise ValueError("图片无法解码，请上传有效 JPEG、PNG 或 WebP") from exc
            relative = str(uuid4()) + ".png"
            path = self._path({"kind": "input", "path": relative})
            try:
                with path.open("xb") as stream:
                    normalized.save(stream, format="PNG")
                return self._register("input", relative, *normalized.size)
            except BaseException:
                path.unlink(missing_ok=True)
                raise

    def _upload_audio(self, content, suffix, filename=None):
        from minimax.audio_media import AudioMedia

        relative = str(uuid4()) + ".wav"
        path = self._path({"kind": "input", "path": relative})
        source = self._path({"kind": "input", "path": str(uuid4()) + suffix})
        try:
            with source.open("xb") as stream:
                stream.write(content)
            info = AudioMedia.normalize(source, path)
            # 原文件名仅作展示，不参与存储路径；同时兼容浏览器传入的 Windows 路径。
            basename = Path((filename or "").replace("\\", "/")).name
            display_name = "".join(char for char in basename if char.isprintable()).strip()[:255]
            return self._register(
                "input",
                relative,
                0,
                0,
                "audio/wav",
                info.duration,
                info.sample_rate,
                info.channels,
                display_name=display_name,
            )
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            source.unlink(missing_ok=True)

    def upload_audio_source(self, stream, filename, *, recording_limit=None):
        """Normalize a spooled long upload with bounded reads; only registration takes the DB lock."""
        from minimax.audio_media import AudioMedia
        from minimax.audio_source_routes import SourceTooLargeError

        if recording_limit is not None and not 0.3 <= recording_limit <= 600:
            raise ValueError("现场录音上限须为 0.3～600 秒")
        suffix = Path(filename or "").suffix.lower()
        if suffix not in {".wav", ".mp3", ".flac", ".webm", ".m4a", ".ogg"}:
            raise ValueError("源录音只支持 WAV、MP3、FLAC、WebM、M4A 或 OGG")
        relative = str(uuid4()) + ".wav"
        path = self._path({"kind": "input", "path": relative})
        try:
            with tempfile.TemporaryDirectory(prefix="source-", dir=path.parent) as folder:
                source = Path(folder) / ("source" + suffix)
                total = 0
                with source.open("xb") as output:
                    while chunk := stream.read(1024 * 1024):
                        total += len(chunk)
                        if total > self.MAX_AUDIO_SOURCE_BYTES:
                            raise SourceTooLargeError("源录音超过 200 MiB 上限")
                        output.write(chunk)
                info = AudioMedia.prepare(
                    source,
                    path,
                    max_duration=recording_limit if recording_limit is not None else 600,
                    browser_recording=suffix in {".webm", ".m4a", ".ogg"},
                    trim_to_limit=recording_limit is not None,
                )
            basename = Path((filename or "").replace("\\", "/")).name
            display_name = "".join(char for char in basename if char.isprintable()).strip()[:255]
            with self.lock:
                return self._register(
                    "input",
                    relative,
                    0,
                    0,
                    "audio/wav",
                    info.duration,
                    info.sample_rate,
                    info.channels,
                    display_name=display_name,
                )
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def upload_video_asset(self, content, filename):
        if Path(filename or "").suffix.lower() != ".mp4":
            raise ValueError("请上传 MP4 视频")
        if len(content) > self.config.max_bytes:
            raise ValueError("视频超过 20 MB 上限")
        basename = Path((filename or "").replace("\\", "/")).name
        name = "".join(c for c in basename if c.isprintable()).strip()[:255]
        with self.lock:
            return self._upload_video(content, filename=name, asset_only=True)

    def _upload_video(self, content, *, filename=None, asset_only=False):
        relative = str(uuid4()) + ".mp4"
        path = self._path({"kind": "input", "path": relative})
        try:
            with path.open("xb") as stream:
                stream.write(content)
            info = (
                HeadSwapMedia.inspect(path, min_seconds=0.3, max_seconds=300)
                if asset_only
                else HeadSwapMedia.inspect(path)
            )
            return self._register(
                "input",
                relative,
                info.width,
                info.height,
                "video/mp4",
                info.duration,
                display_name=filename,
            )
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def reuse(self, file_id, *, media_type="image"):
        with self.lock:
            row = self._file(file_id)
            expected = {"image": "image/png", "video": "video/mp4"}.get(media_type)
            if media_type == "audio":
                expected = row["media_type"] if row["media_type"].startswith("audio/") else None
            if expected is None or row["media_type"] != expected:
                raise ValueError(
                    "只能将图片复用为输入" if media_type == "image" else "请选择对应类型的媒体输入"
                )
            path = self.file_path(file_id)
            if media_type == "audio":
                from minimax.audio_media import AudioMedia

                AudioMedia.inspect(path, max_duration=600.1)
            if media_type == "video":
                from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia

                SegmentedHeadSwapMedia.inspect(path)
            return self._public_file(row)

    def unused_uploads(self, origin="user"):
        self.origins.validate(origin, allow_all=True)
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM files WHERE kind='input' AND deleted=0"
                + (" AND origin=?" if origin != "all" else ""),
                (origin,) if origin != "all" else (),
            ).fetchall()
            return [self._public_file(dict(row)) for row in rows if not self._other_refs(row["id"])]

    def _save(self, job, *, hidden=None):
        if job.get("workflow") in {"avatar_chat", "voice_chat"}:
            job["chat_revision"] = job.get("chat_revision", 0) + 1
        if job["status"] not in self.ACTIVE or hidden:
            self.progress.discard(job["id"])
            if (
                job["workflow"] == "long_video"
                or SegmentedHeadSwap.is_job(job)
                or SegmentedMotionTransfer.is_job(job)
            ):
                for segment in job.get("segments", []):
                    if segment.get("backend_id"):
                        self.progress.discard(segment["backend_id"])
        self.db.execute(
            "UPDATE jobs SET body=?,status=?,delete_outputs_pending=?,hidden=COALESCE(?,hidden) "
            "WHERE id=?",
            (
                json.dumps(job, ensure_ascii=False),
                job["status"],
                bool(job.get("delete_outputs_pending")),
                hidden,
                job["id"],
            ),
        )
        self.db.commit()
        if self.remote is None and self._prepared_cleanup_pending is not None:
            needs_cleanup = (
                job["status"] not in self.ACTIVE
                and bool(job.get("prepared_video") or job.get("prepared_h3"))
                and not job.get("prepared_reclaimed")
            )
            if needs_cleanup:
                self._prepared_cleanup_pending.add(job["id"])
            else:
                self._prepared_cleanup_pending.discard(job["id"])

    def get_job(self, job_id):
        with self.lock:
            row = self.db.execute(
                "SELECT body,hidden,delete_outputs_pending,origin FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError("找不到任务")
            job = json.loads(row["body"])
            queue = getattr(self, "task_queue", None)
            if job["status"] in {"waiting", "cancelled"} and queue is not None:
                if queue.handing_off(job_id):
                    raise KeyError("等待任务正在交接")
                if job["status"] == "waiting":
                    job["queue_position"] = queue.position(job_id)
            job["origin"] = row["origin"]
            if job.get("workflow") == "i2i":
                job.setdefault("edit_model", "qwen")
            job["hidden"] = bool(row["hidden"])
            job["delete_outputs_pending"] = bool(row["delete_outputs_pending"])
            for role in ("inputs", "outputs"):
                job[role] = [
                    self._public_file(self._file(ref["file"]))
                    for ref in self.db.execute(
                        "SELECT file FROM refs WHERE job=? AND role=? ORDER BY rowid",
                        (job_id, role),
                    )
                ]
            return job

    def list_jobs(self):
        with self.lock:
            return [
                self.get_job(row[0])
                for row in self.db.execute("SELECT id FROM jobs WHERE hidden=0 ORDER BY rowid DESC")
            ]

    def active_jobs(self, *, visible_only=False, origin="all", include_waiting=False):
        self.origins.validate(origin, allow_all=True)
        with self.lock:
            statuses = sorted(self.ACTIVE | ({"waiting"} if include_waiting else set()))
            rows = self.db.execute(
                "SELECT id FROM jobs WHERE status IN ("
                + ",".join("?" * len(statuses))
                + ")"
                + (" AND hidden=0" if visible_only else "")
                + (" AND origin=?" if origin != "all" else "")
                + " ORDER BY rowid DESC",
                (*statuses, *((origin,) if origin != "all" else ())),
            ).fetchall()
            return [self.get_job(row["id"]) for row in rows]

    @staticmethod
    def _page(total, page, page_size):
        if not isinstance(page, int) or page < 1:
            raise ValueError("页码必须为正整数")
        if not isinstance(page_size, int) or not 1 <= page_size <= 100:
            raise ValueError("每页数量必须在 1 到 100 之间")
        return min(page, max(1, (total + page_size - 1) // page_size))

    def jobs_page(self, page=1, page_size=12, snapshot=None, *, workflow=None, origin="user"):
        self.origins.validate(origin, allow_all=True)
        if workflow is not None and (
            not isinstance(workflow, str) or workflow not in self.WORKFLOWS | {"image_generation"}
        ):
            raise ValueError("不支持的任务类型")
        with self.lock:
            if snapshot is None:
                snapshot = self.db.execute("SELECT COALESCE(MAX(rowid),0) FROM jobs").fetchone()[0]
            if not isinstance(snapshot, int) or not 0 <= snapshot <= 2**63 - 1:
                raise ValueError("历史快照无效")
            clauses, values = ["hidden=0", "rowid<=?"], [snapshot]
            if workflow is not None:
                if workflow == "image_generation":
                    clauses.append("json_extract(body, '$.workflow') IN (?,?,?,?)")
                    values.extend(("moss", "h3_image", "z_image", "sensenova"))
                else:
                    clauses.append("json_extract(body, '$.workflow')=?")
                    values.append(workflow)
            if origin != "all":
                clauses.append("origin=?")
                values.append(origin)
            where = " AND ".join(clauses)
            total = self.db.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", values).fetchone()[
                0
            ]
            page = self._page(total, page, page_size)
            rows = self.db.execute(
                f"SELECT id FROM jobs WHERE {where} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (*values, page_size, (page - 1) * page_size),
            ).fetchall()
            return {
                "jobs": [self.get_job(row["id"]) for row in rows],
                "total": total,
                "page": page,
                "page_size": page_size,
                "snapshot": snapshot,
            }

    def assets_page(
        self, page=1, page_size=24, query="", media_type=None, source=None, origin="user"
    ):
        self.origins.validate(origin, allow_all=True)
        with self.lock:
            clauses, values = ["deleted=0"], []
            if origin != "all":
                clauses.append("origin=?")
                values.append(origin)
            if media_type:
                if media_type not in {"image", "video", "audio"}:
                    raise ValueError("媒体类型无效")
                clauses.append("media_type LIKE ?")
                values.append(media_type + "/%")
            if source:
                if source not in {"input", "output"}:
                    raise ValueError("资产来源无效")
                clauses.append("kind=?")
                values.append(source)
            if len(query) > 255:
                raise ValueError("文件名搜索过长")
            if query:
                clauses.append("instr(lower(name),lower(?))>0")
                values.append(query)
            where = " AND ".join(clauses)
            total = self.db.execute(f"SELECT COUNT(*) FROM files WHERE {where}", values).fetchone()[
                0
            ]
            page = self._page(total, page, page_size)
            rows = self.db.execute(
                f"SELECT * FROM files WHERE {where} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (*values, page_size, (page - 1) * page_size),
            ).fetchall()
            assets = []
            for row in rows:
                item = self._public_file(row)
                try:
                    available = self._path(row).is_file()
                except (ValueError, OSError):
                    available = False
                job_ids = [
                    ref["job"]
                    for ref in self.db.execute(
                        "SELECT DISTINCT job FROM refs JOIN jobs ON jobs.id=refs.job "
                        "WHERE file=? AND jobs.hidden=0"
                        + (" AND jobs.origin=?" if origin != "all" else "")
                        + " ORDER BY job",
                        (row["id"], origin) if origin != "all" else (row["id"],),
                    )
                ]
                reason = None
                if row["media_type"] == "video/mp4" and row["kind"] != "input":
                    reason = "视频请通过关联任务删除电脑副本"
                elif self._active_refs(row["id"]):
                    reason = "图片仍被执行、排队或状态未知的任务引用，不能清理"
                item.update(
                    source=row["kind"],
                    available=available,
                    job_ids=job_ids,
                    can_delete=reason is None,
                    delete_reason=reason,
                )
                assets.append(item)
            return {"assets": assets, "total": total, "page": page, "page_size": page_size}

    def transcript(self, file_id):
        from minimax.audio_media import AudioMedia

        with tempfile.TemporaryDirectory(prefix="asr-", dir=self.config.data_dir) as folder:
            with self.lock:
                row = self._file(file_id)
                if not row["media_type"].startswith("audio/"):
                    raise ValueError("请选择音频作为识别输入")
                path = self.file_path(file_id)
                snapshot = Path(folder) / ("reference" + path.suffix)
                shutil.copyfile(path, snapshot)
            with snapshot.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            AudioMedia.inspect(snapshot, max_duration=90)
            with self.lock:
                self.file_path(file_id)
                cached = self.db.execute(
                    "SELECT text FROM transcripts WHERE file_id=? AND sha256=?", (file_id, digest)
                ).fetchone()
                if cached:
                    return {"text": cached["text"]}
            if self.remote is not None:
                text = self.remote.transcribe(snapshot)["text"]
            else:
                text = self.transcriber.transcribe(snapshot)
            with self.lock:
                current = self.file_path(file_id)
                with current.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError("音频已变化，请重新识别")
                self.db.execute(
                    "INSERT OR REPLACE INTO transcripts VALUES(?,?,?)", (file_id, digest, text)
                )
                self.db.commit()
            return {"text": text}

    @staticmethod
    def gpu_runtimes(payload):
        workflow = payload.get("workflow")
        if workflow == "lip_sync" and payload.get("lip_sync_model", "soulx") != "h3":
            return {"soulx"}
        return {"voice_chat": {"voice"}, "live_avatar": {"live"}, "avatar_chat": {"avatar"}}.get(
            workflow, {"comfy"}
        )

    def prepare_gpu_task(self, payload, *, continuing=False):
        """校验后由协调器让出缓存，等待时不持有数据库锁。"""
        if not hasattr(self, "voice_calls"):
            return
        if not continuing and not self.task_queue.handing_off(payload.get("id")):
            with self.lock:
                if (
                    isinstance(payload.get("id"), str)
                    and self.db.execute(
                        "SELECT 1 FROM jobs WHERE id=?", (payload["id"],)
                    ).fetchone()
                ):
                    return

        self.validate_gpu_task(payload)
        self.gpu.prepare(self.gpu_runtimes(payload))

    def validate_gpu_task(self, payload):
        if not isinstance(payload.get("id"), str) or str(UUID(payload["id"])) != payload["id"]:
            raise ValueError("任务ID格式无效")
        workflow = payload.get("workflow")
        if not isinstance(workflow, str) or workflow not in self.WORKFLOWS:
            raise ValueError("不支持的任务类型")
        image_workflows = {
            "moss",
            "h3_image",
            "z_image",
            "sensenova",
            "qwen",
            "i2i",
            "i2v",
            "video_head_swap",
            "video_motion_transfer",
        }
        if workflow in image_workflows:
            aspect = payload.get("aspect", "square")
            if not isinstance(aspect, str) or aspect not in self.workflows.ASPECTS:
                raise ValueError("请选择支持的画面比例")
            if type(payload.get("fast", True)) is not bool:
                raise ValueError("快速模式必须为布尔值")
        if workflow in image_workflows | {"tts", "voice_convert", "long_video"} or (
            workflow == "lip_sync" and payload.get("lip_sync_model") == "h3"
        ):
            seed = payload.get("seed")
            if seed is not None and (type(seed) is not int or not 0 <= seed < 2**32):
                raise ValueError("seed 必须在 0 到 4294967295 之间")
        prompt = payload.get("prompt", "")
        if workflow == "music":
            from minimax.music_workflow import MusicWorkflow

            MusicWorkflow.options(payload)
        if workflow != "long_video" and (
            not isinstance(prompt, str)
            or len(prompt) > 8000
            or (
                workflow
                in {
                    "moss",
                    "h3_image",
                    "z_image",
                    "sensenova",
                    "i2i",
                    "i2v",
                    "tts",
                    "live_avatar",
                }
                and not prompt.strip()
            )
        ):
            raise ValueError("提示词为空或长度无效")
        mode = None
        if workflow in {"voice_chat", "avatar_chat", "live_avatar"}:
            if workflow == "live_avatar":
                mode = payload.get("voice_mode") or "description"
            elif workflow == "avatar_chat":
                mode = payload.get("voice_mode") or (
                    "reference" if payload.get("reference_id") else "description"
                )
            else:
                mode = payload.get("voice_mode", "description")
            instruct = payload.get("instruct", "")
            if (
                workflow in {"avatar_chat", "live_avatar"}
                and mode == "reference"
                and instruct is None
            ):
                instruct = ""
            if (
                not isinstance(mode, str)
                or mode not in {"reference", "description"}
                or not isinstance(instruct, str)
                or len(instruct) > 1000
                or (mode == "description" and not instruct.strip())
            ):
                raise ValueError("声音配置无效")
        roles = []
        if workflow in {
            "qwen",
            "i2i",
            "i2v",
            "video_head_swap",
            "video_motion_transfer",
            "avatar_chat",
            "live_avatar",
            "long_video",
            "lip_sync",
            "voice_convert",
        }:
            roles.append("target_id")
        if (
            workflow
            in {"qwen", "video_head_swap", "video_motion_transfer", "lip_sync", "voice_convert"}
            or mode == "reference"
        ):
            roles.append("reference_id")
        if workflow == "i2i" and payload.get("reference_id") is not None:
            roles.append("reference_id")
        if payload.get("image_agent"):
            roles.append("avatar_id")
        if workflow == "long_video":
            self.long_video.validate(payload)
        with self.lock:
            for role in roles:
                identifier = payload.get(role)
                if not isinstance(identifier, str):
                    raise ValueError(
                        "音频素材缺失" if workflow == "voice_convert" else "必要输入素材缺失"
                    )
                self.file_path(identifier)

    def remote_capabilities(self):
        if self.remote is None:
            return None
        return self.remote.capabilities()

    def music_capabilities(self):
        from minimax.music_workflow import music_capabilities

        if self.remote is not None:
            try:
                return self.remote.capabilities()["music"]
            except (httpx.HTTPError, OSError, ValueError, KeyError):
                return {
                    "model": "ACE-Step 1.5 XL-SFT",
                    "precision": "BF16",
                    "available": False,
                    "reason": "无法连接算力节点的音乐生成后端，请稍后重试",
                    "models": [],
                }
        try:
            return music_capabilities(lambda: self.gateway.request("GET", "/object_info"))
        except httpx.HTTPError:
            return {
                "model": "ACE-Step 1.5 XL-SFT",
                "precision": "BF16",
                "available": False,
                "reason": "无法连接音乐生成后端，请稍后重试",
            }

    def video_capabilities(self):
        from minimax.video_models import video_capabilities

        if self.remote is not None:
            try:
                return self.remote.capabilities()["video"]
            except (httpx.HTTPError, OSError, ValueError, KeyError):
                result = video_capabilities({})
                for row in result["models"]:
                    row.update(available=False, reason="无法连接算力节点的视频生成后端，请稍后重试")
                return result
        try:
            return video_capabilities(self.gateway.request("GET", "/object_info"))
        except (httpx.HTTPError, OSError, ValueError):
            result = video_capabilities({})
            for row in result["models"]:
                row.update(available=False, reason="无法连接视频生成后端，请稍后重试")
            return result

    def require_video_model(self, model):
        if model == "h3":
            return
        capability = next(row for row in self.video_capabilities()["models"] if row["id"] == model)
        if not capability["available"]:
            raise ValueError(capability["reason"])

    def motion_transfer_capabilities(self):
        from minimax.wan_animate_workflow import wan_animate_capabilities

        if self.remote is not None:
            try:
                return self.remote.capabilities()["motion_transfer"]
            except (httpx.HTTPError, OSError, ValueError, KeyError):
                return wan_animate_capabilities({})
        try:
            return wan_animate_capabilities(self.gateway.request("GET", "/object_info"))
        except (httpx.HTTPError, OSError, ValueError):
            return wan_animate_capabilities({})

    def require_motion_transfer(self):
        capability = self.motion_transfer_capabilities()
        if not capability.get("available"):
            raise ValueError(capability.get("reason") or "动作迁移模型尚未准备")

    def submit(self, payload):
        if isinstance(payload.get("id"), str):
            try:
                return self.get_job(payload["id"])
            except KeyError:
                pass
        if payload.get("workflow") in {"voice_chat", "avatar_chat", "live_avatar"}:
            return self._submit_now(payload)
        return self.task_queue.submit(payload)

    @gpu_operation
    def _submit_now(self, payload):
        from minimax.speech_delivery import speech_format

        if payload.get("workflow") in {"tts", "voice_convert"}:
            speech_format(payload.get("audio_format", "wav"))
        from minimax.video_models import video_options

        video_model, video_steps = video_options(
            payload.get("workflow"),
            video_model=payload.get("video_model", "h3"),
            video_steps=payload.get("video_steps"),
            seconds=payload.get("seconds", 5),
        )
        if video_model != "h3":
            if isinstance(payload.get("id"), str):
                try:
                    return self.get_job(payload["id"])
                except KeyError:
                    pass
            self.require_video_model(video_model)
        if payload.get("workflow") == "video_motion_transfer":
            if isinstance(payload.get("id"), str):
                try:
                    return self.get_job(payload["id"])
                except KeyError:
                    pass
            self.require_motion_transfer()
        self.workflows.validate_self_correction(
            payload.get("workflow"),
            payload.get("edit_model", "qwen"),
            payload.get("self_correction", False),
        )
        music_options = {}
        comparison_reference = None
        if payload.get("comparison_case"):
            from minimax.music_comparison import MusicComparison

            comparison_reference = MusicComparison(self).validate(payload)
        if payload.get("workflow") == "music":
            from minimax.music_workflow import MusicWorkflow

            music_options = MusicWorkflow.options(payload)
        if payload.get("workflow") == "avatar_chat":
            return self.avatar_chat.start(payload)
        edit_task = payload.get("edit_task", "edit")
        self.workflows.validate_edit_task(
            payload.get("workflow"),
            edit_task,
            payload.get("prompt", ""),
            payload.get("reference_id"),
        )
        edit_model = payload.get("edit_model", "qwen")
        self.workflows.validate_edit_model(payload.get("workflow"), edit_model)
        if payload.get("workflow") == "live_avatar":
            return self.live_avatar.submit(payload)
        if payload.get("workflow") == "long_video":
            return self.long_video.submit(payload)
        if payload.get("workflow") == "lip_sync":
            return self.lip_sync.submit(payload)
        if payload.get("workflow") == "video_head_swap" and self.segmented_head_swap.is_long(
            payload
        ):
            return self.segmented_head_swap.submit(payload)
        if payload.get(
            "workflow"
        ) == "video_motion_transfer" and self.segmented_motion_transfer.is_long(payload):
            return self.segmented_motion_transfer.submit(payload)
        self.prepare_gpu_task(payload)
        if (
            payload.get("workflow") == "tts"
            and payload.get("reference_id")
            and not payload.get("reference_text", "").strip()
        ):
            from minimax.audio_workflow import MODEL_CAPABILITIES as AUDIO_MODEL_CAPABILITIES

            audio_spec = next(
                (
                    item
                    for item in AUDIO_MODEL_CAPABILITIES
                    if item["id"] == (payload.get("audio_model") or "ming3")
                ),
                None,
            )
            if not (audio_spec and audio_spec["capabilities"].get("reference_text_optional")):
                with self.lock:
                    job_id = str(UUID(payload["id"]))
                    if job_id != payload["id"]:
                        raise ValueError("任务 ID 格式无效")
                    try:
                        return self.get_job(job_id)
                    except KeyError:
                        pass
                payload = {
                    **payload,
                    "reference_text": self.transcript(payload["reference_id"])["text"],
                }
        with self.lock:
            job_id = str(UUID(payload["id"]))
            if job_id != payload["id"]:
                raise ValueError("任务 ID 格式无效")
            try:
                return self.get_job(job_id)
            except KeyError:
                pass
            if payload.get("workflow") == "music":
                capability = self.music_capabilities()
                capability = next(
                    (
                        item
                        for item in capability.get("models", [])
                        if item["id"] == music_options["music_engine"]
                    ),
                    {"available": False, "reason": capability.get("reason")},
                )
                if not capability.get("available"):
                    raise ValueError(capability.get("reason") or "音乐模型运行环境或权重尚未准备")
            if (
                self.db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN (?,?,?,?)",
                    tuple(sorted(self.ACTIVE)),
                ).fetchone()[0]
                >= 10
            ):
                raise ValueError("已有 10 个待处理任务，请等待后再生成")
            workflow = payload["workflow"]
            prompt = payload.get("prompt", "").strip()
            if len(prompt) > 8000:
                raise ValueError("提示词过长")
            seed = payload.get("seed")
            seed = secrets.randbelow(2**32) if seed is None else seed
            if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
                raise ValueError("seed 必须在 0 到 4294967295 之间")
            input_ids = []
            if comparison_reference:
                input_ids.append(comparison_reference)
            paths = {}
            target_size = None
            reference_size = None
            if workflow in {"qwen", "i2i", "i2v", "video_head_swap", "video_motion_transfer"}:
                roles = (
                    ("target_id", "reference_id")
                    if workflow in {"qwen", "video_head_swap", "video_motion_transfer"}
                    else ("target_id",)
                )
                if workflow == "i2i" and payload.get("reference_id") is not None:
                    roles += ("reference_id",)
                for key in roles:
                    file_id = payload.get(key)
                    if not file_id:
                        raise ValueError("请上传所需的输入图片")
                    row = self._file(file_id)
                    is_video_target = workflow in {"video_head_swap", "video_motion_transfer"}
                    expected_type = (
                        "video/mp4" if is_video_target and key == "target_id" else "image/png"
                    )
                    if row["kind"] not in {"input", "output"} or row["media_type"] != expected_type:
                        raise ValueError(
                            "动作视频请选择视频，角色图片请选择图片"
                            if workflow == "video_motion_transfer"
                            else "原片请选择视频，参考人像请选择图片"
                            if workflow == "video_head_swap"
                            else "只能使用图片作为输入"
                        )
                    self.file_path(file_id)
                    paths[key] = "minimax-mobile/" + row["path"]
                    if row["kind"] == "output":
                        paths[key] += " [output]"
                    input_ids.append(file_id)
                    if key == "target_id":
                        target_size = (row["width"], row["height"])
                    if key == "reference_id":
                        reference_size = (row["width"], row["height"])
            audio_options = {}
            source_duration = None
            if workflow in {"tts", "voice_convert"}:
                audio_options = {
                    "audio_model": payload.get("audio_model")
                    or ("meanvc2" if workflow == "voice_convert" else "ming3"),
                    "language": payload.get("language", "Chinese"),
                    "voice": payload.get("voice", ""),
                    "instruct": payload.get("instruct", ""),
                    "reference_text": payload.get("reference_text", ""),
                    "conversion_mode": payload.get("conversion_mode", "preserve"),
                }
                roles = (
                    ("target_id", "reference_id")
                    if workflow == "voice_convert"
                    else ("reference_id",)
                )
                for key in roles:
                    file_id = payload.get(key)
                    if not file_id:
                        if workflow == "voice_convert":
                            raise ValueError("请上传源音频和目标参考音频")
                        continue
                    row = self._file(file_id)
                    if not row["media_type"].startswith("audio/"):
                        raise ValueError("请选择音频输入")
                    from minimax.audio_media import AudioMedia

                    is_source = workflow == "voice_convert" and key == "target_id"
                    info = AudioMedia.inspect(
                        self.file_path(file_id), max_duration=600 if is_source else 90
                    )
                    if is_source:
                        source_duration = info.duration
                    if workflow == "voice_convert" and info.duration < 0.5:
                        raise ValueError("声音转换的源录音和目标参考音均须至少 0.5 秒")
                    paths[key] = "minimax-mobile/" + row["path"]
                    if row["kind"] == "output":
                        paths[key] += " [output]"
                    input_ids.append(file_id)
            graph = (
                {}
                if workflow in {"video_head_swap", "video_motion_transfer"}
                else self.workflows.build(
                    workflow,
                    prompt=prompt,
                    aspect=payload.get("aspect", "square"),
                    seed=seed,
                    target=paths.get("target_id"),
                    reference=paths.get("reference_id"),
                    fast=payload.get("fast", True),
                    self_correction=payload.get("self_correction", False),
                    edit_model=edit_model,
                    edit_task=edit_task,
                    seconds=payload.get("seconds", 5),
                    video_model=video_model,
                    video_steps=video_steps if workflow == "i2v" else None,
                    target_size=target_size,
                    reference_size=reference_size,
                    **audio_options,
                    **music_options,
                    prefix=f"minimax-mobile/{job_id}/result",
                )
            )
            job = {
                "id": job_id,
                "workflow": workflow,
                "prompt": prompt,
                "seed": seed,
                "seconds": payload.get("seconds", 5),
                "aspect": payload.get("aspect", "square"),
                "fast": payload.get("fast", True),
                "created_at": datetime.fromtimestamp(self.config.clock(), UTC).isoformat(),
                "status": "submitting",
                "error": None,
                "inputs": [],
                "outputs": [],
                "graph": graph,
            }
            if workflow == "i2v":
                job.update(
                    video_model=video_model,
                    video_steps=video_steps,
                    video_sample_frames=graph["104"]["inputs"]["length"],
                )
            if workflow in {"i2i", "qwen"}:
                job["edit_model"] = edit_model
                if workflow == "i2i":
                    job["edit_task"] = edit_task
                if edit_model in {"moss", "h3_image"}:
                    job["fast"] = False
            if workflow == "sensenova" or (workflow == "i2i" and edit_model == "sensenova"):
                job["self_correction"] = payload.get("self_correction", False)
            if workflow == "h3_image":
                job["fast"] = False
            if workflow in {"tts", "voice_convert"}:
                job.update(
                    audio_options,
                    audio_format=payload.get("audio_format", "wav"),
                    target_id=payload.get("target_id"),
                    reference_id=payload.get("reference_id"),
                )
            if workflow == "music":
                from minimax.music_workflow import MUSIC_MODELS

                spec = MUSIC_MODELS[music_options["music_engine"]]
                job.update(
                    music_options, music_model=spec["label"], music_precision=spec["precision"]
                )
                if payload.get("comparison_case"):
                    job["comparison_case"] = payload["comparison_case"]
            if source_duration is not None:
                job["source_duration"] = source_duration
            if self.remote is None and workflow in {"video_head_swap", "video_motion_transfer"}:
                job["prepared_video"] = f"minimax-mobile/{job_id}/source.mp4"
            if self.remote is not None:
                job["remote_agent"] = True
                if workflow in {"video_head_swap", "video_motion_transfer"}:
                    job["remote_media_offload"] = True
                was_waiting = self.task_queue.handing_off(job_id)
                self.origins.insert_job(job)
                for file_id in set(input_ids):
                    self.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, file_id, "inputs"))
                self.db.commit()
                self.sending.add(job_id)
                remote_inputs = {}
                if payload.get("target_id") and workflow in {
                    "qwen",
                    "i2i",
                    "i2v",
                    "video_head_swap",
                    "video_motion_transfer",
                    "voice_convert",
                }:
                    remote_inputs["target"] = payload["target_id"]
                if payload.get("reference_id") and workflow in {
                    "qwen",
                    "i2i",
                    "video_head_swap",
                    "video_motion_transfer",
                    "tts",
                    "voice_convert",
                }:
                    remote_inputs["reference"] = payload["reference_id"]
                remote_params = {
                    "prompt": prompt,
                    "aspect": payload.get("aspect", "square"),
                    "seed": seed,
                    "fast": payload.get("fast", True),
                    "self_correction": payload.get("self_correction", False),
                    "edit_model": edit_model,
                    "edit_task": edit_task,
                    "seconds": payload.get("seconds", 5),
                    "video_model": video_model,
                    "video_steps": video_steps if workflow == "i2v" else None,
                    **audio_options,
                    **music_options,
                }
            else:
                was_waiting = False
                remote_inputs = None
                remote_params = None
                self.origins.insert_job(job)
                for file_id in set(input_ids):
                    self.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, file_id, "inputs"))
                self.db.commit()
                self.sending.add(job_id)
        try:
            if self.remote is not None:
                return self._send_remote(
                    job,
                    workflow,
                    remote_params,
                    remote_inputs,
                    original_payload=payload,
                    was_waiting=was_waiting,
                )
            if workflow in {"video_head_swap", "video_motion_transfer"}:
                # 路径和引用已持久化，耗时媒体处理不占用会话与任务读取锁。
                try:
                    prepared = self._prepared_path(job)
                    prepared.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    if workflow == "video_motion_transfer":
                        from minimax.motion_transfer_media import MotionTransferMedia

                        info = MotionTransferMedia.prepare(
                            self.file_path(payload["target_id"]), prepared
                        )
                    else:
                        info = HeadSwapMedia.prepare(self.file_path(payload["target_id"]), prepared)
                    graph = self.workflows.build(
                        workflow,
                        prompt=prompt,
                        seed=seed,
                        target=job["prepared_video"],
                        reference=paths["reference_id"],
                        video_info=info,
                        prefix=f"minimax-mobile/{job_id}/result",
                    )
                    with self.lock:
                        # 预处理期间用户可移除历史，合并最新记录保全延迟清理标记。
                        job = self.get_job(job_id)
                        job.update(
                            graph=graph,
                            seconds=info.duration,
                            video_frames=info.frame_count,
                            video_has_audio=info.has_audio,
                        )
                        self._save(job)
                except Exception as exc:
                    with self.lock:
                        job = self.get_job(job_id)
                        job.update(status="failed", error=f"视频准备失败：{exc}")
                        self._cleanup_prepared(job)
                        self._save(job)
                    raise
            return self._send(job, graph)
        finally:
            with self.lock:
                self.sending.discard(job_id)

    def _send(self, job, graph):
        try:
            response = self.gateway.request(
                "POST", "/prompt", {"prompt_id": job["id"], "prompt": graph}
            )
            if (
                response.get("prompt_id") != job["id"]
                or response.get("error")
                or response.get("node_errors")
            ):
                raise ValueError("ComfyUI 未确认任务 ID 或返回节点错误")
            status, error = "queued", None
        except MobileRejected as exc:
            status, error = "failed", str(exc)
        except (httpx.HTTPError, OSError, ValueError):
            status, error = "unknown", "提交结果暂不明确，正在核对原任务；请勿重复提交"
        with self.lock:
            current = self.get_job(job["id"])
            if current["status"] in {"submitting", "unknown"}:
                current.update(status=status, error=error)
                if status == "failed":
                    self._cleanup_prepared(current)
                self._save(current)
            return self.get_job(job["id"])

    def _build_remote_inputs(self, input_map):
        staged = {}
        for role, file_id in input_map.items():
            with self.lock:
                row = self._file(file_id)
                path = self.file_path(file_id)
            digest = self.remote.ensure_blob(path)
            entry = {"sha256": digest, "filename": path.name}
            if row.get("width") and row.get("height"):
                entry["width"] = row["width"]
                entry["height"] = row["height"]
            staged[role] = entry
        return staged

    def _send_remote(
        self, job, workflow, params, input_map, *, original_payload=None, was_waiting=False
    ):
        from minimax.gpu_coordinator import GpuBusyError, GpuReleaseError, GpuUnavailableError

        try:
            remote_inputs = self._build_remote_inputs(input_map)
            response = self.remote.submit_job(
                {
                    "task_id": job["id"],
                    "workflow": workflow,
                    "params": params,
                    "inputs": remote_inputs,
                }
            )
            status = response.get("status", "queued")
            error = response.get("error")
            metrics = response.get("metrics") or {}
        except (GpuBusyError, GpuUnavailableError, GpuReleaseError) as exc:
            if was_waiting and original_payload is not None:
                self.task_queue.requeue(job["id"], original_payload, str(exc))
            else:
                with self.lock:
                    current = self.get_job(job["id"])
                    current.update(status="failed", error=str(exc))
                    self._save(current)
            raise
        except MobileRejected as exc:
            status, error, metrics = "failed", str(exc), {}
        except (httpx.HTTPError, OSError, ValueError):
            status, error, metrics = (
                "unknown",
                "提交结果暂不明确，正在核对原任务；请勿重复提交",
                {},
            )
        with self.lock:
            current = self.get_job(job["id"])
            if metrics:
                for key in (
                    "seconds",
                    "video_frames",
                    "video_has_audio",
                    "video_execution_seconds",
                    "video_sampling_cached",
                ):
                    if key in metrics:
                        current[key] = metrics[key]
            if current["status"] in {"submitting", "unknown"}:
                current.update(status=status, error=error)
                self._save(current)
            return self.get_job(job["id"])

    def _refresh_remote_job(self, job):
        try:
            remote_job = self.remote.get_job(job["id"])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                with self.lock:
                    current = self.get_job(job["id"])
                    if current["hidden"] and current["status"] in {"unknown", "submitting"}:
                        current.update(
                            status="failed",
                            error="作业已从历史移除，算力节点确认不存在，已释放图片引用",
                        )
                    elif current["status"] in self.ACTIVE:
                        current.update(
                            status="unknown",
                            error="算力节点暂时查不到任务；可能已清理或重启，未自动重发",
                        )
                    self._save(current)
                return
            with self.lock:
                current = self.get_job(job["id"])
                if current["status"] in self.ACTIVE:
                    current["error"] = "暂时无法核对算力节点，任务和图片仍保留"
                    self._save(current)
            return
        except (httpx.HTTPError, OSError, ValueError):
            with self.lock:
                current = self.get_job(job["id"])
                if current["status"] in self.ACTIVE:
                    current["error"] = "暂时无法核对算力节点，任务和图片仍保留"
                    self._save(current)
            return

        status = remote_job.get("status")
        metrics = remote_job.get("metrics") or {}
        if status in self.ACTIVE and remote_job.get("progress"):
            self.progress.update(job["id"], remote_job["progress"])
        if status == "completed":
            artifacts = [
                item
                for item in remote_job.get("artifacts", [])
                if isinstance(item, dict) and item.get("role", "output") == "output"
            ]
            if not artifacts:
                with self.lock:
                    current = self.get_job(job["id"])
                    current.update(status="failed", error="任务完成但没有可读取的结果")
                    self._save(current)
                return
            try:
                downloaded = []
                for item in artifacts:
                    name = item["name"]
                    dest = self._path({"kind": "output", "path": f"{job['id']}/{name}"})
                    self.remote.download_artifact(job["id"], name, item["sha256"], dest)
                    downloaded.append(f"{job['id']}/{name}")
            except (httpx.HTTPError, OSError, ValueError) as exc:
                with self.lock:
                    current = self.get_job(job["id"])
                    current["error"] = f"下载生成结果失败，稍后重试：{exc}"
                    self._save(current)
                return
            with self.lock:
                current = self.get_job(job["id"])
                if current["status"] not in self.ACTIVE:
                    return
                for key in (
                    "seconds",
                    "video_frames",
                    "video_has_audio",
                    "video_execution_seconds",
                    "video_sampling_cached",
                ):
                    if key in metrics:
                        current[key] = metrics[key]
                try:
                    for relative in downloaded:
                        self._output_file(current, relative)
                except (ValueError, OSError) as exc:
                    current.update(status="failed", error=f"生成结果无法读取：{exc}")
                    self._save(current)
                    return
                outputs = self.get_job(current["id"])["outputs"]
                current.update(
                    status="completed" if outputs else "failed",
                    error=None if outputs else "任务完成但没有可读取的结果",
                )
                self._save(current)
            with suppress(Exception):
                self.remote.delete_job(job["id"])
            return

        with self.lock:
            current = self.get_job(job["id"])
            if current["status"] not in self.ACTIVE:
                return
            if status == "failed":
                current.update(
                    status="failed",
                    error=remote_job.get("error") or "生成失败",
                )
                self._save(current)
                with suppress(Exception):
                    self.remote.delete_job(job["id"])
            elif status in {"queued", "running", "unknown"}:
                current.update(status=status, error=remote_job.get("error"))
                self._save(current)

    def _load_prepared_cleanup_pending(self) -> set[str]:
        pending: set[str] = set()
        for row in self.db.execute(
            "SELECT id, body FROM jobs WHERE status NOT IN (?,?,?,?) "
            "AND (body LIKE '%\"prepared_video\"%' OR body LIKE '%\"prepared_h3\"%') "
            "AND body NOT LIKE '%\"prepared_reclaimed\": true%'",
            tuple(sorted(self.ACTIVE)),
        ).fetchall():
            data = json.loads(row["body"])
            if (data.get("prepared_video") or data.get("prepared_h3")) and not data.get(
                "prepared_reclaimed"
            ):
                pending.add(row["id"])
        return pending

    def refresh(self, stopped=None):
        for snapshot in self.active_jobs():
            job = snapshot
            if job["workflow"] in {"live_avatar", "avatar_chat", "voice_chat"}:
                continue
            if self.segmented_head_swap.is_job(job):
                if stopped is not None and stopped.is_set():
                    return
                self.segmented_head_swap.refresh(job)
                continue
            if self.segmented_motion_transfer.is_job(job):
                if stopped is not None and stopped.is_set():
                    return
                self.segmented_motion_transfer.refresh(job)
                continue
            if job["workflow"] == "long_video":
                if stopped is not None and stopped.is_set():
                    return
                self.long_video.refresh(job)
                continue
            if (
                self.remote is None
                and job["workflow"] == "lip_sync"
                and not self.lip_sync.h3.is_job(job)
            ):
                continue
            if stopped is not None and stopped.is_set():
                return
            if job["status"] not in self.ACTIVE:
                continue
            if self.remote is not None:
                with self.lock:
                    if job["id"] in self.sending:
                        continue
                self._refresh_remote_job(job)
                continue
            # 提交期间读取的空快照，不能在提交结束后用作失联证据。
            with self.lock:
                sending_at_read = job["id"] in self.sending
                if (
                    sending_at_read
                    and (
                        job["workflow"] in {"video_head_swap", "video_motion_transfer"}
                        or self.lip_sync.h3.is_job(job)
                    )
                    and not job["graph"]
                ):
                    # 本地预处理还没发送，ComfyUI 空历史不是失联证据。
                    continue
            try:
                history = self.gateway.request("GET", "/history/" + job["id"])
                record = history.get(job["id"])
                queue = self.gateway.request("GET", "/queue") if not record else {}
                with self.lock:
                    job = self.get_job(job["id"])
                    if job["status"] not in self.ACTIVE:
                        continue
                    retire = (
                        job["hidden"]
                        and job["status"] == "unknown"
                        and not sending_at_read
                        and job["id"] not in self.sending
                        and job["id"] not in history
                    )
                    if retire:
                        retire = job["id"] not in self._queue_job_ids(queue)
                    self._apply_snapshot(job, record, queue)
                    if retire and job["status"] == "unknown":
                        job.update(
                            status="failed",
                            error="作业已从历史移除，ComfyUI 确认历史和队列均不存在，已废弃并释放图片引用",
                        )
                    if job["status"] not in self.ACTIVE:
                        self._cleanup_prepared(job)
                    self._save(job)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError):
                with self.lock:
                    job = self.get_job(job["id"])
                    if job["status"] in self.ACTIVE:
                        job["error"] = "暂时无法核对 ComfyUI，任务和图片仍保留"
                        self._save(job)

        with self.lock:
            # 远程模式下视频预处理在 GPU Agent 端完成，NAS 本地无需扫描回收。
            if self.remote is None:
                if self._prepared_cleanup_pending is None:
                    self._prepared_cleanup_pending = self._load_prepared_cleanup_pending()
                for job_id in list(self._prepared_cleanup_pending):
                    try:
                        terminal = self.get_job(job_id)
                    except KeyError:
                        self._prepared_cleanup_pending.discard(job_id)
                        continue
                    if (
                        terminal["status"] not in self.ACTIVE
                        and (terminal.get("prepared_video") or terminal.get("prepared_h3"))
                        and not terminal.get("prepared_reclaimed")
                    ):
                        self._cleanup_prepared(terminal)
                        self._save(terminal)
                    else:
                        self._prepared_cleanup_pending.discard(job_id)
            pending = self.db.execute(
                "SELECT id FROM jobs WHERE delete_outputs_pending=1 AND hidden=1 "
                "AND status NOT IN (?,?,?,?)",
                tuple(sorted(self.ACTIVE)),
            ).fetchall()
            for row in pending:
                if stopped is not None and stopped.is_set():
                    return
                if row["id"] not in self.sending:
                    self._delete_job_outputs(self.get_job(row["id"]))

        if stopped is None or not stopped.is_set():
            self.task_queue.dispatch()

    @staticmethod
    def _queue_job_ids(queue):
        # 不完整的队列响应不能充当「已不在队列」的证据。
        if not isinstance(queue, dict):
            raise ValueError("队列格式错误")
        ids = set()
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

    def _apply_snapshot(self, job, record, queue):
        if record is not None and not isinstance(record, dict):
            raise ValueError("任务历史格式错误")
        if record:
            if job["workflow"] == "i2v":
                from minimax.video_models import execution_metrics

                job.update(execution_metrics(record))
            status = record.get("status", {})
            if not isinstance(status, dict):
                raise ValueError("任务状态格式错误")
            if status.get("status_str") == "error":
                job.update(
                    status="failed",
                    error="生成失败："
                    + json.dumps(status.get("messages", []), ensure_ascii=False)[-1800:],
                )
                try:
                    self._collect_outputs(job, record)
                except (ValueError, OSError) as exc:
                    job["error"] += f"；部分结果无法读取：{exc}"
            elif status.get("completed"):
                try:
                    self._collect_outputs(job, record)
                except (ValueError, OSError) as exc:
                    job.update(status="failed", error=f"生成结果无法读取：{exc}")
                    return
                outputs = self.get_job(job["id"])["outputs"]
                job.update(
                    status="completed" if outputs else "failed",
                    error=None if outputs else "任务完成但没有可读取的结果",
                )
        elif any(item[1] == job["id"] for item in queue.get("queue_running", [])):
            job.update(status="running", error=None)
        elif any(item[1] == job["id"] for item in queue.get("queue_pending", [])):
            job.update(status="queued", error=None)
        else:
            self._collect_disk_outputs(job)
            job.update(
                status="unknown", error="服务端暂时查不到任务；可能已重启。未自动重发，清理暂不可用"
            )

    def _collect_outputs(self, job, record):
        if self.lip_sync.h3.is_job(job):
            self.lip_sync.h3.collect(job, record)
            return
        expected = f"minimax-mobile/{job['id']}"
        outputs = record.get("outputs", {})
        if job["workflow"] in {"video_head_swap", "video_motion_transfer"}:
            outputs = {"92": outputs["92"]} if "92" in outputs else {}
        for value in outputs.values():
            for image in value.get("images", []) + value.get("audio", []):
                if image.get("type") != "output" or image.get("subfolder") != expected:
                    raise ValueError("结果不属于该任务的专用目录")
                name = image["filename"]
                if Path(name).name != name:
                    raise ValueError("结果文件名无效")
                self._output_file(job, f"{job['id']}/{name}")
        self._collect_disk_outputs(job)

    def _collect_disk_outputs(self, job):
        directory = self._path({"kind": "output", "path": job["id"]})
        suffixes = (
            (("wav", "flac", "mp3", "png") if job.get("image_agent") else ("wav", "flac", "mp3"))
            if job["workflow"] in {"tts", "voice_convert", "voice_chat", "music"}
            else (
                ("mp4",)
                if job["workflow"]
                in {
                    "i2v",
                    "video_head_swap",
                    "video_motion_transfer",
                    "lip_sync",
                    "long_video",
                    "live_avatar",
                }
                else ("png",)
            )
        )
        for suffix in suffixes:
            for path in directory.glob(f"result_*.{suffix}"):
                self._output_file(job, f"{job['id']}/{path.name}")

    def _output_file(self, job, relative, *, audio_info=None):
        if self.segmented_head_swap.is_job(job):
            return self.segmented_head_swap.register(job, relative)
        if self.segmented_motion_transfer.is_job(job):
            return self.segmented_motion_transfer.register(job, relative)
        if job["workflow"] == "live_avatar":
            return self.live_avatar.register(job, relative)
        if job["workflow"] == "long_video":
            return self.long_video.register(job, relative)
        path = self._path({"kind": "output", "path": relative})
        cleanup_pending = bool(job.get("cleanup_requested") or job.get("delete_outputs_pending"))
        conversion = job["workflow"] == "voice_convert"
        expected_duration = job.get("source_duration")
        if (
            conversion
            and expected_duration is None
            and job.get("target_id")
            and not cleanup_pending
        ):
            from minimax.audio_media import AudioMedia

            expected_duration = AudioMedia.inspect(
                self.file_path(job["target_id"]), max_duration=600
            ).duration
        if (
            job["workflow"] in {"tts", "voice_convert", "voice_chat"}
            and not cleanup_pending
            and path.suffix == ".wav"
        ):
            from minimax.speech_delivery import prepare_speech_output

            path = (
                prepare_speech_output(job, path, expected_duration)
                if conversion
                else prepare_speech_output(job, path)
            )
            relative = str(path.relative_to(self.roots["output"]))
        video = job["workflow"] in {"i2v", "video_head_swap", "video_motion_transfer", "lip_sync"}
        agent_image = (
            job["workflow"] == "voice_chat" and job.get("image_agent") and path.suffix == ".png"
        )
        audio = (
            job["workflow"] in {"tts", "voice_convert", "voice_chat", "music"} and not agent_image
        )
        if path.suffix not in (
            {".wav", ".flac", ".mp3"} if audio else ({".mp4"} if video else {".png"})
        ):
            raise ValueError("生成结果媒体类型与任务不符")
        # 先登记归属，损坏结果也能清理；清理过程不再依赖媒体解码成功。
        media_type = {".wav": "audio/wav", ".flac": "audio/flac", ".mp3": "audio/mpeg"}.get(
            path.suffix, "video/mp4" if video else "image/png"
        )
        file = self._register(
            "output", relative, 0, 0, media_type, origin=self.origins.job_origin(job["id"])
        )
        self.db.execute(
            "INSERT OR IGNORE INTO refs VALUES(?,?,?)", (job["id"], file["id"], "outputs")
        )
        self.db.commit()
        if job.get("cleanup_requested") or job.get("delete_outputs_pending"):
            return
        if job["workflow"] == "voice_chat" and audio:
            # 流式回答被打断后可短于300ms，按已写入的PCM样本计时。
            if path.suffix == ".mp3":
                if audio_info is None:
                    from minimax.audio_media import AudioMedia

                    audio_info = AudioMedia.inspect(path, max_duration=60.2, min_duration=0)
                if (audio_info.sample_rate, audio_info.channels) != (24000, 1):
                    raise ValueError("通话音频格式或时长无效")
                duration = audio_info.duration
            else:
                with wave.open(str(path), "rb") as stream:
                    if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
                        1,
                        2,
                        24000,
                    ) or not 0 < stream.getnframes() <= 60 * 24000:
                        raise ValueError("通话音频格式或时长无效")
                    duration = stream.getnframes() / 24000
            self.db.execute(
                "UPDATE files SET duration=?,sample_rate=24000,channels=1 WHERE id=?",
                (duration, file["id"]),
            )
            self.db.commit()
            return self._public_file(self._file(file["id"]))
        if audio:
            from minimax.audio_media import AudioMedia

            music = job["workflow"] == "music"
            mp3_margin = 0.2 if path.suffix == ".mp3" and not music else 0.0
            info = AudioMedia.validate_output(
                path,
                max_duration=(
                    600.1
                    if conversion
                    else (TTS_MAX_SECONDS + 0.1 if job["workflow"] == "tts" else 180.1)
                )
                + mp3_margin,
                expected_duration=job["music_seconds"]
                if music and job.get("music_engine", "ace") == "ace"
                else (expected_duration if conversion else None),
                duration_tolerance=0.25 + mp3_margin,
            )
            if music:
                from minimax.music_workflow import MUSIC_MODELS

                expected_rate = MUSIC_MODELS[job.get("music_engine", "ace")]["sample_rate"]
                if (info.sample_rate, info.channels) != (expected_rate, 2):
                    raise ValueError(f"音乐输出必须为{expected_rate}Hz立体声")
                if path.name.startswith("result_"):
                    job.setdefault("music_source_id", file["id"])
            self.db.execute(
                "UPDATE files SET duration=?,sample_rate=?,channels=? WHERE id=?",
                (info.duration, info.sample_rate, info.channels, file["id"]),
            )
            self.db.commit()
            return
        if job["workflow"] in {"video_head_swap", "video_motion_transfer"}:
            width, height, duration = MediaProbe.head_swap(
                path, expected_frames=job["video_frames"], expected_audio=job["video_has_audio"]
            )
        elif video:
            if job["workflow"] == "lip_sync":
                width, height, duration = MediaProbe.video(
                    path, min_duration=0.001, max_duration=60.05
                )
                expected_size = (job.get("output_width", 512), job.get("output_height", 512))
                if (width, height) != expected_size:
                    raise ValueError("对口型视频尺寸与输入画幅对应的请求尺寸不符")
            else:
                width, height, duration = MediaProbe.video(path)
            tolerance = 0.05 if job["workflow"] == "lip_sync" else 1 / 24
            if abs(duration - job.get("seconds", 5)) > tolerance:
                raise ValueError("视频时长与所选时长不一致")
        else:
            with Image.open(path) as image:
                image.verify()
                width, height = image.size
            duration = None
        self.db.execute(
            "UPDATE files SET width=?,height=?,duration=? WHERE id=?",
            (width, height, duration, file["id"]),
        )
        self.db.commit()
        return self._public_file(self._file(file["id"]))

    def _prepared_path(self, job):
        expected = f"minimax-mobile/{job['id']}/source.mp4"
        if job.get("prepared_video") != expected or str(UUID(job["id"])) != job["id"]:
            raise ValueError("预处理文件不属于该任务")
        return self._path({"kind": "input", "path": f"{job['id']}/source.mp4"})

    def _cleanup_prepared(self, job):
        if self.segmented_head_swap.is_job(job):
            self.segmented_head_swap.cleanup(job)
            return
        if self.segmented_motion_transfer.is_job(job):
            self.segmented_motion_transfer.cleanup(job)
            return
        if job["workflow"] == "long_video":
            self.long_video.cleanup(job)
            return
        if self.lip_sync.h3.is_job(job):
            self.lip_sync.h3.cleanup(job)
            return
        if not job.get("prepared_video") or job.get("prepared_reclaimed"):
            return
        try:
            path = self._prepared_path(job)
            path.unlink(missing_ok=True)
            with suppress(FileNotFoundError):
                path.parent.rmdir()
            job["prepared_reclaimed"] = True
            job.pop("prepared_cleanup_error", None)
        except (ValueError, OSError) as exc:
            job["prepared_cleanup_error"] = str(exc)

    def _other_refs(self, file_id, excluding=None):
        for ref in self.db.execute("SELECT job FROM refs WHERE file=?", (file_id,)):
            job = self.get_job(ref[0])
            released = job["status"] in {"deleted", "cancelled"} or (
                job.get("cleanup_requested") and job["status"] not in self.ACTIVE
            )
            if ref[0] != excluding and not released:
                return True
        return False

    @staticmethod
    def _batch_ids(ids):
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 100
            or any(not isinstance(value, str) or not value or len(value) > 128 for value in ids)
        ):
            raise ValueError("请选择 1 到 100 个有效编号")
        return list(dict.fromkeys(ids))

    def _delete_job_outputs(self, job):
        results = []
        if job["workflow"] == "voice_chat":
            try:
                self.voice_diagnostics.delete(job["id"])
            except (sqlite3.Error, OSError):
                results.append(
                    {"id": job["id"], "deleted": False, "error": "调用诊断删除失败，请重试"}
                )
        self._cleanup_prepared(job)
        if job.get("prepared_cleanup_error"):
            results.append(
                {"id": job["id"], "deleted": False, "error": job["prepared_cleanup_error"]}
            )
        try:
            # 归属登记不依赖解码，损坏的生成结果也应能删除。
            self._collect_disk_outputs({**job, "cleanup_requested": True})
        except (OSError, ValueError, KeyError) as exc:
            results.append({"id": job["id"], "deleted": False, "error": str(exc)})
        refs = self.db.execute(
            "SELECT file FROM refs WHERE job=? AND role='outputs'", (job["id"],)
        ).fetchall()
        for ref in refs:
            file_id = ref["file"]
            try:
                file = self._file(file_id)
                if file["kind"] != "output" or Path(file["path"]).parts[0] != job["id"]:
                    raise ValueError("结果不属于该任务的专用目录")
                if self._other_refs(file_id, job["id"]):
                    raise ValueError("结果仍被其他任务引用，不能清理")
                self._delete_file(file_id)
                results.append({"id": file_id, "deleted": True, "error": None})
            except (OSError, ValueError, KeyError) as exc:
                results.append({"id": file_id, "deleted": False, "error": str(exc)})
        if all(item["deleted"] for item in results):
            try:
                self._prune_job_directory(job["id"])
            except (OSError, ValueError) as exc:
                results.append({"id": job["id"], "deleted": False, "error": str(exc)})
        success = all(item["deleted"] for item in results)
        if success and job["workflow"] == "voice_chat":
            self.voice_calls.journal.delete(job["id"])
        if success and self.remote is not None:
            with suppress(Exception):
                self.remote.delete_job(job["id"])
        error = None if success else "；".join(item["error"] for item in results if item["error"])
        job.update(
            status="deleted" if success else "delete_failed",
            error=error,
            delete_outputs_pending=not success,
        )
        self._save(job, hidden=True if success else None)
        return {
            "id": job["id"],
            "deleted": success,
            "pending": False,
            "error": error,
            "file_results": results,
        }

    def delete_jobs(self, ids):
        ids = self._batch_ids(ids)
        results = []
        with self.lock:
            for job_id in ids:
                try:
                    job = self.get_job(job_id)
                except KeyError:
                    results.append(
                        {
                            "id": job_id,
                            "deleted": False,
                            "pending": False,
                            "error": "找不到任务",
                            "file_results": [],
                        }
                    )
                    continue
                if job["status"] == "waiting":
                    job = self.task_queue.cancel(job_id)
                job["delete_outputs_pending"] = True
                if job["status"] in self.ACTIVE or job_id in self.sending:
                    self._save(job, hidden=True)
                    diagnostic_error = None
                    if job["workflow"] == "voice_chat":
                        try:
                            self.voice_diagnostics.delete(job_id)
                        except (sqlite3.Error, OSError):
                            diagnostic_error = "调用诊断删除失败，后台清理将重试"
                    results.append(
                        {
                            "id": job_id,
                            "deleted": diagnostic_error is None,
                            "pending": True,
                            "error": diagnostic_error,
                            "file_results": [],
                        }
                    )
                else:
                    self._save(job)
                    results.append(self._delete_job_outputs(job))
        return {"results": results}

    def _active_refs(self, file_id):
        return (
            self.db.execute(
                "SELECT 1 FROM refs JOIN jobs ON jobs.id=refs.job "
                "WHERE file=? AND jobs.status IN (?,?,?,?,?) LIMIT 1",
                (file_id, *sorted(self.ACTIVE | {"waiting"})),
            ).fetchone()
            is not None
        )

    def delete_assets(self, ids):
        ids = self._batch_ids(ids)
        results = []
        with self.lock:
            for file_id in ids:
                try:
                    row = self._file(file_id)
                    if row["media_type"] == "video/mp4" and row["kind"] != "input":
                        raise ValueError("生成视频请通过任务清理")
                    if self._active_refs(file_id):
                        raise ValueError("图片仍被执行、排队或状态未知的任务引用，不能清理")
                    self._delete_file(file_id)
                    results.append({"id": file_id, "deleted": True, "error": None})
                except (KeyError, ValueError, OSError) as exc:
                    results.append({"id": file_id, "deleted": False, "error": str(exc)})
        return {"results": results}

    def _prune_job_directory(self, job_id):
        try:
            if str(UUID(job_id)) != job_id:
                return []
        except (ValueError, TypeError, AttributeError):
            return []
        row = self.db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None or row["status"] in self.ACTIVE or job_id in self.sending:
            return []
        removed = []

        def prune(relative):
            path = self._path({"kind": "output", "path": relative})
            try:
                for child in path.iterdir():
                    if not child.is_symlink() and child.is_dir():
                        prune(str(child.relative_to(self.roots["output"])))
                # 原子地拒绝非空目录，避免扫描后新生成的文件被误删。
                path.rmdir()
            except FileNotFoundError:
                return
            except OSError as exc:
                if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                    raise
            else:
                removed.append(relative)

        prune(job_id)
        return removed

    def prune_empty_job_directories(self, job_ids=None):
        removed = []
        with self.lock:
            if job_ids is None:
                job_ids = [
                    row["id"]
                    for row in self.db.execute(
                        "SELECT id FROM jobs WHERE status NOT IN (?,?,?,?)",
                        tuple(sorted(self.ACTIVE)),
                    )
                ]
            for job_id in job_ids:
                try:
                    removed.extend(self._prune_job_directory(job_id))
                except (OSError, ValueError) as exc:
                    logging.getLogger(__name__).warning("作业 %s 空目录回收失败：%s", job_id, exc)
        return removed

    def _delete_file(self, file_id):
        row = self._file(file_id)
        path = self._path(row)
        path.unlink(missing_ok=True)
        if row["kind"] == "output" and len(Path(row["path"]).parts) > 1:
            try:
                self._prune_job_directory(Path(row["path"]).parts[0])
            except (OSError, ValueError) as exc:
                raise ValueError(f"文件已移除，但空目录清理失败，可重试：{exc}") from exc
        self.db.execute("UPDATE files SET deleted=1 WHERE id=?", (file_id,))
        self.db.commit()

    def delete_upload(self, file_id):
        with self.lock:
            if self._other_refs(file_id):
                raise ValueError("图片仍被任务引用，不能清理")
            if self._file(file_id)["kind"] != "input":
                raise ValueError("结果请通过任务清理")
            self._delete_file(file_id)
            return {"deleted": True}

    def delete_job_files(self, job_id):
        with self.lock:
            job = self.get_job(job_id)
            if job["status"] in self.ACTIVE:
                raise ValueError("任务仍在执行、排队或状态未确认，不能清理")
            job["cleanup_requested"] = True
            self._cleanup_prepared(job)
            self._collect_disk_outputs(job)
            ids = {
                ref[0] for ref in self.db.execute("SELECT file FROM refs WHERE job=?", (job_id,))
            }
            self._save(job)
            results = []
            if job.get("prepared_cleanup_error"):
                results.append(
                    {"id": job_id, "deleted": False, "error": job["prepared_cleanup_error"]}
                )
            for file_id in ids:
                try:
                    if self._other_refs(file_id, job_id):
                        raise ValueError("图片仍被其他任务引用；清理那些任务后可重试")
                    self._delete_file(file_id)
                    results.append({"id": file_id, "deleted": True, "error": None})
                except (OSError, ValueError) as exc:
                    results.append({"id": file_id, "deleted": False, "error": str(exc)})
            if all(item["deleted"] for item in results):
                try:
                    self._prune_job_directory(job_id)
                except (OSError, ValueError) as exc:
                    results.append(
                        {"id": job_id, "deleted": False, "error": f"空作业目录清理失败：{exc}"}
                    )
            success = all(item["deleted"] for item in results)
            if success and job["workflow"] == "voice_chat":
                self.voice_calls.journal.delete(job["id"])
            if success and self.remote is not None:
                with suppress(Exception):
                    self.remote.delete_job(job["id"])
            job.update(
                status="deleted" if success else "delete_failed",
                error=None if success else "部分文件删除失败，可重试",
            )
            self._save(job)
            return {"deleted": success, "results": results}

    def new_session(self):
        with self.lock:
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.db.execute("DELETE FROM sessions WHERE expires < ?", (self.config.clock(),))
            self.db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    csrf,
                    self.config.clock() + 30 * 86400,
                ),
            )
            self.db.commit()
            return token, csrf

    def change_password(self, password):
        if (
            not 6 <= len(password) <= 128
            or password != password.strip()
            or any(ord(char) < 32 for char in password)
        ):
            raise ValueError("口令需为 6 到 128 个字符，不能带首尾空格或换行")
        with self.lock:
            path = self.config.password_file
            if path is None:
                raise ValueError("口令由环境变量管理，请在启动配置中修改")
            if path.is_symlink():
                raise ValueError("口令配置不能是符号链接")
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                changed, _, _ = set_key(path, "MOBILE_PASSWORD", password, quote_mode="always")
                if not changed:
                    raise ValueError("口令配置未保存")
                path.chmod(0o600)
            except OSError as exc:
                raise ValueError("无法保存口令配置，请检查文件权限") from exc
            self.config.password = password
            self.db.execute("DELETE FROM sessions")
            self.db.execute(
                "INSERT OR REPLACE INTO settings VALUES('password',?)",
                (hashlib.sha256(password.encode()).hexdigest(),),
            )
            self.db.commit()
            return self.new_session()

    def session(self, token):
        with self.lock:
            row = self.db.execute(
                "SELECT csrf FROM sessions WHERE token=? AND expires>?",
                (hashlib.sha256((token or "").encode()).hexdigest(), self.config.clock()),
            ).fetchone()
            return row[0] if row else None

    def logout(self, token):
        with self.lock:
            self.db.execute(
                "DELETE FROM sessions WHERE token=?",
                (hashlib.sha256((token or "").encode()).hexdigest(),),
            )
            self.db.commit()
