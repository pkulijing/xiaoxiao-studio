"""从永久停用的测试库迁入选定作业；迁移后源库只读归档，主站统一管理媒体。"""

import argparse
import fcntl
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

ACTIVE = ("submitting", "queued", "running", "unknown")


def media_path(comfy, kind, relative):
    if kind not in {"input", "output"} or not isinstance(relative, str):
        raise ValueError("媒体归属无效")
    root = comfy / kind / "minimax-mobile"
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("媒体必须使用目录内相对路径")
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()) or path == root:
        raise ValueError("媒体路径越界")
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError("媒体包含符号链接")
        if part == root:
            break
    if not path.is_file():
        raise ValueError(f"媒体缺失：{relative}")
    return path


def import_jobs(source, target, job_ids, comfy, backup):
    source, target, comfy, backup = map(Path, (source, target, comfy, backup))
    if not source.is_file() or not target.is_file() or source.samefile(target):
        raise ValueError("须提供不同且存在的测试库与主库")
    if not job_ids or len(set(job_ids)) != len(job_ids):
        raise ValueError("请选择不重复的作业ID")
    report = {"jobs_inserted": 0, "files_inserted": 0, "refs_inserted": 0, "job_ids": job_ids}
    with (target.parent / "server.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("请先停止生产网站，避免迁移期间并发写入") from exc
        with (
            closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)) as dst,
        ):
            src.row_factory = dst.row_factory = sqlite3.Row
            src.execute("BEGIN")
            columns = {}
            for table in ("jobs", "files", "refs"):
                names = [row[1] for row in src.execute(f"PRAGMA table_info({table})")]
                if not names or names != [
                    row[1] for row in dst.execute(f"PRAGMA table_info({table})")
                ]:
                    raise ValueError(f"两库结构不一致：{table}")
                columns[table] = names
            if dst.execute(
                "SELECT count(*) FROM jobs WHERE status IN (?,?,?,?)", ACTIVE
            ).fetchone()[0]:
                raise ValueError("主站仍有活动任务")
            jobs, refs, files = [], [], {}
            for job_id in job_ids:
                row = src.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                if (
                    row is None
                    or row["status"] != "completed"
                    or row["hidden"]
                    or row["delete_outputs_pending"]
                ):
                    raise ValueError("只迁移可见的已完成作业")
                body = json.loads(row["body"])
                if (
                    body.get("id") != job_id
                    or body.get("workflow") != "long_video"
                    or body.get("status") != "completed"
                ):
                    raise ValueError("作业内容与持久状态不一致")
                job_refs = src.execute(
                    "SELECT * FROM refs WHERE job=? ORDER BY rowid", (job_id,)
                ).fetchall()
                if body.get("final_id") not in {
                    ref["file"] for ref in job_refs if ref["role"] == "outputs"
                }:
                    raise ValueError("缺少合并成片归属")
                for ref in job_refs:
                    if ref["role"] not in {"inputs", "outputs"}:
                        raise ValueError("媒体引用角色无效")
                    file = src.execute("SELECT * FROM files WHERE id=?", (ref["file"],)).fetchone()
                    if file is None or file["deleted"]:
                        raise ValueError("引用媒体不存在或已删除")
                    media_path(comfy, file["kind"], file["path"])
                    files[file["id"]] = tuple(file)
                for segment in body.get("segments", []):
                    for key in ("video_path", "tail_path"):
                        media_path(comfy, "output", segment[key])
                jobs.append(tuple(row))
                refs.extend(tuple(ref) for ref in job_refs)
            backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
            with closing(sqlite3.connect(backup)) as saved:
                dst.backup(saved)
            with dst:
                dst.execute("BEGIN IMMEDIATE")
                for table, rows in (("files", list(files.values())), ("jobs", jobs)):
                    names = columns[table]
                    quoted = ",".join(f'"{name}"' for name in names)
                    placeholders = ",".join("?" for _ in names)
                    for values in rows:
                        existing = dst.execute(
                            f"SELECT * FROM {table} WHERE id=?", (values[0],)
                        ).fetchone()
                        if existing is not None:
                            if tuple(existing) != values:
                                raise ValueError(f"目标已有不同内容的{table}记录，拒绝覆盖")
                            continue
                        dst.execute(f"INSERT INTO {table}({quoted}) VALUES({placeholders})", values)
                        report[f"{table}_inserted"] += 1
                for ref in refs:
                    result = dst.execute(
                        "INSERT OR IGNORE INTO refs(job,file,role) VALUES(?,?,?)", ref
                    )
                    report["refs_inserted"] += result.rowcount
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("迁移后数据库完整性校验失败，保留备份供恢复")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, required=True, help="须为已停止且不再执行媒体清理的测试库"
    )
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--comfy", type=Path, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("job_ids", nargs="+")
    args = parser.parse_args()
    print(
        json.dumps(
            import_jobs(args.source, args.target, args.job_ids, args.comfy, args.backup),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
