"""将一个既有音乐案例导入主站；默认只预览，实际迁移要求两端服务停止。"""

import argparse
import fcntl
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path, PurePosixPath

from minimax.result_names import ResultNames


class MusicCaseImport:
    def __init__(self, source, target, comfy):
        self.source, self.target, self.comfy = Path(source), Path(target), Path(comfy)

    @staticmethod
    def db(path, *, readonly=True):
        connection = sqlite3.connect(f"file:{path}?mode={'ro' if readonly else 'rw'}", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def tables(db):
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def separate(self):
        if (self.source / "mobile.sqlite3").samefile(self.target / "mobile.sqlite3"):
            raise ValueError("源和目标不能是同一数据库")

    def load(self):
        self.separate()
        case_bytes = (self.source / "music-comparison/case.json").read_bytes()
        case = json.loads(case_bytes)
        if not isinstance(case.get("id"), str) or not case["id"]:
            raise ValueError("源案例缺少ID")
        destination = self.target / "music-comparison/case.json"
        if destination.exists():
            existing = json.loads(destination.read_text())
            if (
                any(
                    existing.get(k) != case.get(k)
                    for k in ("id", "prompt", "lyrics", "music_seconds")
                )
                or existing["reference_file"]["id"] != case["reference_file"]["id"]
            ):
                raise ValueError("目标案例冲突")
        with (
            closing(self.db(self.source / "mobile.sqlite3")) as source,
            closing(self.db(self.target / "mobile.sqlite3")) as target,
        ):
            jobs = [
                dict(row)
                for row in source.execute(
                    "SELECT * FROM jobs WHERE json_extract(body,'$.comparison_case')=?",
                    (case["id"],),
                )
            ]
            if not jobs:
                raise ValueError("源案例没有任务")
            for row in jobs:
                parsed = json.loads(row["body"])
                if parsed.get("status") not in {"completed", "failed", "deleted", "delete_failed"}:
                    raise ValueError("源案例仍有活动任务，请先停止并完成收尾")
                if parsed.get("workflow") != "music":
                    raise ValueError("案例包含非音乐任务")
                existing = target.execute(
                    "SELECT body FROM jobs WHERE id=?", (row["id"],)
                ).fetchone()
                if existing:
                    old = json.loads(existing["body"])
                    if any(
                        old.get(k) != parsed.get(k)
                        for k in (
                            "workflow",
                            "comparison_case",
                            "music_engine",
                            "seed",
                            "prompt",
                            "lyrics",
                        )
                    ):
                        raise ValueError("任务ID冲突")
            ids = [row["id"] for row in jobs]
            placeholders = ",".join("?" for _ in ids)
            refs = [
                tuple(row)
                for row in source.execute(
                    f"SELECT job,file,role FROM refs WHERE job IN ({placeholders})", ids
                )
            ]
            if (
                "music_reviews" in self.tables(source)
                and source.execute(
                    f"SELECT 1 FROM music_reviews WHERE job IN ({placeholders}) LIMIT 1", ids
                ).fetchone()
            ):
                raise ValueError("源案例已含独立评审记录，须先扩展迁移范围，不能丢弃")
            file_ids = {row[1] for row in refs}
            for key in ("reference_file", "reference_matched_file"):
                if item := case.get(key):
                    file_ids.add(item["id"])
            marks = ",".join("?" for _ in file_ids)
            files = [
                dict(row)
                for row in source.execute(
                    f"SELECT * FROM files WHERE id IN ({marks}) ORDER BY rowid", sorted(file_ids)
                )
            ]
            if {row["id"] for row in files} != file_ids:
                raise ValueError("源案例文件引用不完整")
            hashes = {}
            for row in files:
                relative = PurePosixPath(row["path"])
                if (
                    row["kind"] not in {"input", "output"}
                    or relative.is_absolute()
                    or ".." in relative.parts
                    or "\\" in row["path"]
                ):
                    raise ValueError("素材路径无效")
                base = (self.comfy / row["kind"] / "minimax-mobile").resolve()
                path = base / row["path"]
                if not path.resolve().is_relative_to(base):
                    raise ValueError("素材路径越界")
                if not row["deleted"]:
                    with path.open("rb") as stream:
                        hashes[row["id"]] = hashlib.file_digest(stream, "sha256").hexdigest()
                old = target.execute(
                    "SELECT id,kind,path FROM files WHERE id=? OR path=?", (row["id"], row["path"])
                ).fetchall()
                if any(
                    (r["id"], r["kind"], r["path"]) != (row["id"], row["kind"], row["path"])
                    for r in old
                ):
                    raise ValueError("素材ID或路径冲突")
            names = [
                dict(row)
                for row in source.execute(
                    f"SELECT * FROM result_names WHERE file_id IN ({marks})", sorted(file_ids)
                )
            ]
            title_ids = {row["title_key"] for row in names if row["title_key"]}
            titles = [
                dict(row)
                for row in source.execute("SELECT * FROM result_titles")
                if row["id"] in title_ids
            ]
            counters = {
                row["family"]: row["value"]
                for row in source.execute("SELECT * FROM result_name_counters")
                if row["family"] in {name["family"] for name in names}
            }
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "case": {k: case.get(k) for k in ("id", "prompt", "lyrics", "music_seconds")},
                    "jobs": sorted(ids),
                    "files": [
                        (r["id"], r["kind"], r["path"], hashes.get(r["id"]))
                        for r in sorted(files, key=lambda r: r["id"])
                    ],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return {
            "case": case,
            "case_bytes": case_bytes,
            "jobs": jobs,
            "files": files,
            "refs": refs,
            "names": names,
            "titles": titles,
            "counters": counters,
            "hashes": hashes,
            "fingerprint": fingerprint,
        }

    def plan(self):
        data = self.load()
        return {
            "case": data["case"]["id"],
            "jobs": len(data["jobs"]),
            "files": len(data["files"]),
            "refs": len(data["refs"]),
            "ratings": sum(bool(json.loads(r["body"]).get("music_rating")) for r in data["jobs"]),
            "fingerprint": data["fingerprint"],
            "apply": False,
        }

    def apply(self):
        self.separate()
        with ExitStack() as stack:
            for folder in (self.source, self.target):
                lock = stack.enter_context((folder / "server.lock").open("a"))
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise ValueError("请先停止源和目标网站服务，再执行迁移") from error
            with closing(self.db(self.target / "mobile.sqlite3", readonly=False)) as db:
                db.execute("BEGIN IMMEDIATE")
                staged, published = None, False
                destination = self.target / "music-comparison/case.json"
                try:
                    data = self.load()
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS music_imports(case_id TEXT PRIMARY KEY, manifest TEXT NOT NULL)"
                    )
                    marker = db.execute(
                        "SELECT manifest FROM music_imports WHERE case_id=?", (data["case"]["id"],)
                    ).fetchone()
                    if marker:
                        saved = json.loads(marker["manifest"])
                        if saved["fingerprint"] != data["fingerprint"]:
                            raise ValueError("已导入案例与当前源数据冲突")
                        result = {**saved, "already_imported": True, "imported_jobs": 0}
                    else:
                        new_jobs = 0
                        for row in data["jobs"]:
                            body = json.loads(row["body"])
                            new_jobs += db.execute(
                                "INSERT OR IGNORE INTO jobs(id,body,status,hidden,delete_outputs_pending,origin) VALUES(?,?,?,?,?,?)",
                                (
                                    row["id"],
                                    row["body"],
                                    row.get("status", body["status"]),
                                    row.get("hidden", 0),
                                    row.get("delete_outputs_pending", 0),
                                    row.get("origin", "user"),
                                ),
                            ).rowcount
                        for row in data["files"]:
                            columns = (
                                "id",
                                "kind",
                                "path",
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
                            values = [
                                row.get(k, "user" if k == "origin" else None) for k in columns
                            ]
                            db.execute(
                                f"INSERT OR IGNORE INTO files({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                                values,
                            )
                        db.executemany(
                            "INSERT OR IGNORE INTO refs(job,file,role) VALUES(?,?,?)", data["refs"]
                        )
                        for row in data["titles"]:
                            old = db.execute(
                                "SELECT prompt FROM result_titles WHERE id=?", (row["id"],)
                            ).fetchone()
                            if old and old["prompt"] != row["prompt"]:
                                raise ValueError("标题缓存冲突")
                            db.execute(
                                "INSERT OR IGNORE INTO result_titles(id,prompt,state,title) VALUES(?,?,?,?)",
                                (row["id"], row["prompt"], row["state"], row["title"]),
                            )
                        existing_counters = {
                            r["family"]: r["value"]
                            for r in db.execute("SELECT * FROM result_name_counters")
                        }
                        renamed = []
                        file_map = {r["id"]: r for r in data["files"]}
                        for row in data["names"]:
                            if db.execute(
                                "SELECT 1 FROM result_names WHERE file_id=?", (row["file_id"],)
                            ).fetchone():
                                continue
                            number = row["number"]
                            if row["family"] in existing_counters:
                                number = db.execute(
                                    "INSERT INTO result_name_counters VALUES(?,1) ON CONFLICT(family) DO UPDATE SET value=value+1 RETURNING value",
                                    (row["family"],),
                                ).fetchone()[0]
                            db.execute(
                                "INSERT INTO result_names VALUES(?,?,?,?,?)",
                                (
                                    row["file_id"],
                                    row["family"],
                                    number,
                                    row["stage"],
                                    row["title_key"],
                                ),
                            )
                            if number != row["number"]:
                                file = file_map[row["file_id"]]
                                title = (
                                    db.execute(
                                        "SELECT title FROM result_titles WHERE id=?",
                                        (row["title_key"],),
                                    ).fetchone()
                                    if row["title_key"]
                                    else None
                                )
                                name = ResultNames._name(
                                    {**row, "number": number},
                                    title[0] if title else "",
                                    file["path"],
                                )
                                db.execute(
                                    "UPDATE files SET name=? WHERE id=?", (name, row["file_id"])
                                )
                                renamed.append(
                                    {"file_id": row["file_id"], "old": file["name"], "new": name}
                                )
                        for family, value in data["counters"].items():
                            db.execute(
                                "INSERT INTO result_name_counters VALUES(?,?) ON CONFLICT(family) DO UPDATE SET value=MAX(value,excluded.value)",
                                (family, value),
                            )
                        result = {
                            "case": data["case"]["id"],
                            "fingerprint": data["fingerprint"],
                            "imported_jobs": new_jobs,
                            "files": len(data["files"]),
                            "renamed_downloads": renamed,
                            "already_imported": False,
                        }
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(
                        dir=destination.parent, delete=False
                    ) as stream:
                        staged = Path(stream.name)
                        stream.write(data["case_bytes"])
                        stream.flush()
                        os.fsync(stream.fileno())
                    if not destination.exists():
                        os.link(staged, destination)
                        published = True
                    if not marker:
                        db.execute(
                            "INSERT INTO music_imports VALUES(?,?)",
                            (data["case"]["id"], json.dumps(result, ensure_ascii=False)),
                        )
                    db.commit()
                    return result
                except BaseException:
                    db.rollback()
                    if (
                        published
                        and staged
                        and destination.exists()
                        and destination.samefile(staged)
                    ):
                        destination.unlink()
                    raise
                finally:
                    if staged:
                        staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--comfy", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    importer = MusicCaseImport(args.source, args.target, args.comfy)
    print(
        json.dumps(
            importer.apply() if args.apply else importer.plan(), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
