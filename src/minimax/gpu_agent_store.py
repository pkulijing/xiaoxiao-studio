"""Persistent blob LRU cache, job metadata store, and isolated ComfyUI staging."""

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path

from minimax.gpu_agent_protocol import (
    validate_artifact_name,
    validate_sha256,
    validate_task_id,
)

TERMINAL_STATUSES = frozenset({"completed", "failed"})
MAX_BLOB_BYTES = 250 * 1024 * 1024


class GpuAgentStore:
    def __init__(
        self,
        state_dir: Path,
        comfy_dir: Path,
        *,
        blob_max_bytes: int = 10 * 1024**3,
        clock: Callable[[], float] = time.time,
    ):
        self.state_dir = Path(state_dir)
        self.comfy_dir = Path(comfy_dir)
        self.blob_max_bytes = int(blob_max_bytes)
        self.clock = clock
        self._lock = threading.RLock()
        self._pins: dict[str, set[str]] = {}

        self.blobs_dir = self.state_dir / "blobs"
        self.jobs_dir = self.state_dir / "jobs"
        self.input_root = self.comfy_dir / "input" / "minimax-agent"
        self.output_root = self.comfy_dir / "output" / "minimax-agent"
        for directory in (self.blobs_dir, self.jobs_dir, self.input_root, self.output_root):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if directory.is_symlink():
                raise ValueError(f"Agent 目录不能是符号链接：{directory}")
        self._restore_pins()

    def _restore_pins(self) -> None:
        with self._lock:
            for record in self.list_jobs():
                if record.get("status") not in TERMINAL_STATUSES:
                    task_id = record.get("task_id")
                    pinned = {sha for sha in record.get("pinned_blobs", []) if isinstance(sha, str)}
                    if isinstance(task_id, str) and pinned:
                        self._pins[task_id] = pinned

    def _guard_path(self, root: Path, path: Path) -> Path:
        for part in (path, *path.parents):
            if part.is_symlink():
                raise ValueError("路径包含符号链接")
            if part == root:
                break
        if not path.resolve().is_relative_to(root.resolve()) or path == root:
            raise ValueError("路径超出专用目录")
        return path

    def has_blob(self, sha256: str) -> bool:
        digest = validate_sha256(sha256)
        with self._lock:
            path = self._guard_path(self.blobs_dir, self.blobs_dir / digest)
            if not path.is_file():
                return False
            now = self.clock()
            with suppress(OSError):
                os.utime(path, (now, now))
            return True

    def blob_path(self, sha256: str) -> Path:
        digest = validate_sha256(sha256)
        with self._lock:
            path = self._guard_path(self.blobs_dir, self.blobs_dir / digest)
            if not path.is_file():
                raise KeyError(f"缺少输入 Blob：{digest}")
            now = self.clock()
            with suppress(OSError):
                os.utime(path, (now, now))
            return path

    def commit_blob_file(self, sha256: str, temp_path: Path) -> int:
        digest = validate_sha256(sha256)
        target = self._guard_path(self.blobs_dir, self.blobs_dir / digest)
        hasher = hashlib.sha256()
        total = 0
        with temp_path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                hasher.update(chunk)
        if hasher.hexdigest() != digest:
            temp_path.unlink(missing_ok=True)
            raise ValueError("上传 Blob 的 SHA256 校验不一致")
        with self._lock:
            os.replace(temp_path, target)
            now = self.clock()
            with suppress(OSError):
                os.utime(target, (now, now))
            self._evict_blobs_locked()
        return total

    def put_blob_stream(
        self, sha256: str, chunks: Iterable[bytes], *, max_bytes: int = MAX_BLOB_BYTES
    ) -> int:
        digest = validate_sha256(sha256)
        target = self._guard_path(self.blobs_dir, self.blobs_dir / digest)
        hasher = hashlib.sha256()
        total = 0
        temporary: Path | None = None
        try:
            fd, name = tempfile.mkstemp(prefix=".upload-", dir=self.blobs_dir)
            temporary = Path(name)
            with os.fdopen(fd, "wb") as stream:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"输入 Blob 超过 {max_bytes // (1024 * 1024)} MiB 上限")
                    hasher.update(chunk)
                    stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            if hasher.hexdigest() != digest:
                raise ValueError("上传 Blob 的 SHA256 校验不一致")
            with self._lock:
                os.replace(temporary, target)
                temporary = None
                now = self.clock()
                with suppress(OSError):
                    os.utime(target, (now, now))
                self._evict_blobs_locked()
            return total
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _pinned_set_locked(self) -> set[str]:
        pinned: set[str] = set()
        for items in self._pins.values():
            pinned.update(items)
        return pinned

    def _evict_blobs_locked(self) -> None:
        if self.blob_max_bytes <= 0:
            return
        entries: list[tuple[float, int, Path, str]] = []
        total = 0
        for path in self.blobs_dir.iterdir():
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, path, path.name))
            total += stat.st_size
        if total <= self.blob_max_bytes:
            return
        pinned = self._pinned_set_locked()
        entries.sort(key=lambda item: item[0])
        for _mtime, size, path, name in entries:
            if total <= self.blob_max_bytes:
                break
            if name in pinned:
                continue
            with suppress(OSError):
                path.unlink(missing_ok=True)
                total -= size

    def pin(self, task_id: str, sha256s: Iterable[str]) -> list[str]:
        canonical = validate_task_id(task_id)
        digests = sorted({validate_sha256(item) for item in sha256s})
        with self._lock:
            self._pins[canonical] = set(digests)
        return digests

    def unpin(self, task_id: str) -> None:
        canonical = validate_task_id(task_id)
        with self._lock:
            self._pins.pop(canonical, None)
            self._evict_blobs_locked()

    def _job_file(self, task_id: str) -> Path:
        canonical = validate_task_id(task_id)
        return self._guard_path(self.jobs_dir, self.jobs_dir / f"{canonical}.json")

    def save_job(self, record: dict) -> dict:
        canonical = validate_task_id(record["task_id"])
        record = {**record, "task_id": canonical}
        target = self._job_file(canonical)
        temporary: Path | None = None
        with self._lock:
            try:
                fd, name = tempfile.mkstemp(prefix=".job-", dir=self.jobs_dir)
                temporary = Path(name)
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(record, stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
                temporary = None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            if record.get("status") in TERMINAL_STATUSES:
                self._pins.pop(canonical, None)
            elif record.get("pinned_blobs"):
                self._pins[canonical] = {str(sha) for sha in record["pinned_blobs"]}
        return record

    def load_job(self, task_id: str) -> dict:
        target = self._job_file(task_id)
        with self._lock:
            if not target.is_file():
                raise KeyError(f"找不到任务：{task_id}")
            return json.loads(target.read_text(encoding="utf-8"))

    def list_jobs(self) -> list[dict]:
        with self._lock:
            records = []
            for path in self.jobs_dir.glob("*.json"):
                if path.name.startswith(".") or path.is_symlink():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "task_id" in data:
                        records.append(data)
                except (OSError, ValueError):
                    continue
            return records

    def input_dir(self, task_id: str) -> Path:
        canonical = validate_task_id(task_id)
        return self._guard_path(self.input_root, self.input_root / canonical)

    def output_dir(self, task_id: str) -> Path:
        canonical = validate_task_id(task_id)
        return self._guard_path(self.output_root, self.output_root / canonical)

    def stage_blob(self, task_id: str, sha256: str, filename: str) -> Path:
        canonical = validate_task_id(task_id)
        safe_name = validate_artifact_name(filename)
        with self._lock:
            source = self.blob_path(sha256)
            folder = self.input_dir(canonical)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination = self._guard_path(folder, folder / safe_name)
            if destination.exists():
                destination.unlink()
            try:
                os.link(source, destination)
            except OSError:
                shutil.copyfile(source, destination)
            return destination

    def artifact_path(self, task_id: str, name: str) -> Path:
        canonical = validate_task_id(task_id)
        safe_name = validate_artifact_name(name)
        folder = self.output_dir(canonical)
        path = self._guard_path(folder, folder / safe_name)
        if not path.is_file():
            raise KeyError(f"找不到产物：{safe_name}")
        return path

    def cleanup_job_files(self, task_id: str) -> None:
        canonical = validate_task_id(task_id)
        with self._lock:
            for root in (self.input_root, self.output_root):
                folder = self._guard_path(root, root / canonical)
                if folder.exists():
                    shutil.rmtree(folder)

    def delete_job(self, task_id: str) -> bool:
        canonical = validate_task_id(task_id)
        with self._lock:
            self._pins.pop(canonical, None)
            self.cleanup_job_files(canonical)
            job_file = self._job_file(canonical)
            existed = job_file.exists()
            job_file.unlink(missing_ok=True)
            self._evict_blobs_locked()
            return existed

    def prune_expired(self, max_age_seconds: float = 86400) -> list[str]:
        now = self.clock()
        removed: list[str] = []
        with self._lock:
            for record in self.list_jobs():
                if record.get("status") not in TERMINAL_STATUSES:
                    continue
                updated = record.get("updated_at_epoch")
                if isinstance(updated, (int, float)) and now - updated >= max_age_seconds:
                    task_id = record["task_id"]
                    self.delete_job(task_id)
                    removed.append(task_id)
        return removed
