"""根据开发验收报告整理历史来源；预览、执行与撤销使用同一份清单。"""

import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

_ORIGINS = {"user", "development"}
_REFERENCE_KEYS = {
    "source",
    "sources",
    "reference",
    "references",
    "input",
    "inputs",
    "original",
    "originals",
    "source_job",
    "reference_job",
    "input_job",
}


def _connect(database, *, write=False):
    database = Path(database).resolve(strict=True)
    connection = sqlite3.connect(f"{database.as_uri()}?mode={'rw' if write else 'ro'}", uri=True)
    connection.row_factory = sqlite3.Row
    for table in ("jobs", "files"):
        columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        if "origin" not in columns:
            connection.close()
            raise ValueError("数据库尚未完成来源迁移，请先运行新版网站服务")
    return connection


def _walk(value, pointer=""):
    if isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, f"{pointer}/{index}")
    elif isinstance(value, dict):
        for key in ("job_id", "task_id"):
            if isinstance(value.get(key), str) and value[key]:
                yield value[key], f"{pointer}/{key}"
        task_object = (
            isinstance(value.get("workflow"), str) and ("outputs" in value or "status" in value)
        ) or all(key in value for key in ("output", "seed", "prompt"))
        if task_object and isinstance(value.get("id"), str) and value["id"]:
            yield value["id"], f"{pointer}/id"
        for key, child in value.items():
            if key.lower() not in _REFERENCE_KEYS:
                escaped = key.replace("~", "~0").replace("/", "~1")
                yield from _walk(child, f"{pointer}/{escaped}")


def _evidence(docs, exclude_rounds=()):
    roots = [docs] if isinstance(docs, (str, Path)) else docs
    evidence, errors = {}, []
    for root in roots:
        found, failed = _root_evidence(Path(root).resolve(strict=True), exclude_rounds)
        errors.extend(failed)
        for identifier, items in found.items():
            for item in items:
                previous = evidence.setdefault(identifier, [])
                if not any(
                    all(old[key] == item[key] for key in ("path", "pointer", "sha256"))
                    for old in previous
                ):
                    evidence[identifier].append(item)
    return evidence, errors


def _root_evidence(docs, exclude_rounds):
    evidence, errors = {}, []
    for directory in sorted(docs.iterdir()):
        match = re.match(r"^(\d+)-", directory.name)
        if not directory.is_dir() or not match or int(match[1]) in exclude_rounds:
            continue
        for path in sorted((directory / "assets").rglob("*.json")):
            if path.is_symlink() or not path.resolve().is_relative_to(docs):
                continue
            relative = path.relative_to(docs).as_posix()
            try:
                data = path.read_bytes()
                value = json.loads(data)
            except (OSError, ValueError) as exc:
                errors.append({"path": relative, "error": str(exc)})
                continue
            digest = hashlib.sha256(data).hexdigest()
            for identifier, pointer in _walk(value):
                item = {
                    "docs_root": str(docs),
                    "path": relative,
                    "pointer": pointer,
                    "sha256": digest,
                }
                if item not in evidence.setdefault(identifier, []):
                    evidence[identifier].append(item)
    return evidence, errors


def _refs(db, identifier):
    return [
        dict(row)
        for row in db.execute(
            "SELECT refs.job,refs.role,jobs.origin FROM refs LEFT JOIN jobs ON jobs.id=refs.job "
            "WHERE refs.file=? ORDER BY refs.job,refs.role",
            (identifier,),
        )
    ]


def build_report(database, docs, *, confirmed_job_ids=(), exclude_rounds=()):
    """只读生成候选；仅明确审定的新建测试任务进入可执行变更清单。"""
    roots = [docs] if isinstance(docs, (str, Path)) else docs
    roots = sorted({str(Path(root).resolve(strict=True)) for root in roots})
    evidence, errors = _evidence(roots, exclude_rounds)
    db = _connect(database)
    try:
        db.execute("BEGIN")
        jobs = {row["id"]: row["origin"] for row in db.execute("SELECT id,origin FROM jobs")}
        matched = set(evidence) & jobs.keys()
        confirmed = set(confirmed_job_ids)
        if confirmed - matched:
            raise ValueError("已确认任务缺少匹配证据：" + ", ".join(sorted(confirmed - matched)))
        changes = [
            {
                "kind": "jobs",
                "id": identifier,
                "before": "user",
                "after": "development",
                "evidence": evidence[identifier],
            }
            for identifier in sorted(confirmed)
            if jobs[identifier] == "user"
        ]
        shared = []
        for row in db.execute("SELECT id,kind,origin FROM files ORDER BY id"):
            references = _refs(db, row["id"])
            producers = {ref["job"] for ref in references if ref["role"] == "outputs"}
            if row["kind"] != "output" or not producers.intersection(confirmed):
                continue
            exclusive = all(
                ref["job"] in confirmed or ref["origin"] == "development" for ref in references
            )
            if not exclusive:
                shared.append({"id": row["id"], "references": references})
            elif row["origin"] == "user":
                changes.append(
                    {
                        "kind": "files",
                        "id": row["id"],
                        "before": "user",
                        "after": "development",
                        "references": references,
                        "evidence": [
                            item
                            for identifier in sorted(producers & confirmed)
                            for item in evidence[identifier]
                        ],
                    }
                )
        return {
            "version": 1,
            "database": str(Path(database).resolve()),
            "docs": roots,
            "exclude_rounds": sorted(exclude_rounds),
            "changes": changes,
            "candidates": [
                {"id": identifier, "origin": jobs[identifier], "evidence": evidence[identifier]}
                for identifier in sorted(matched)
            ],
            "confirmed_jobs": sorted(confirmed),
            "matched_jobs": sorted(matched),
            "missing_jobs": sorted(evidence.keys() - jobs.keys()),
            "already_development": sorted(i for i in matched if jobs[i] == "development"),
            "shared_files": shared,
            "errors": errors,
        }
    finally:
        db.close()


def _validate_report(database, report, *, undo=False):
    if report.get("preview_only"):
        raise ValueError("只读审计副本清单不可执行，请针对实际数据库重新生成")
    if report.get("version") != 1 or report.get("database") != str(Path(database).resolve()):
        raise ValueError("清单版本或目标数据库不匹配")
    confirmed = set(report["confirmed_jobs"])
    candidates = {candidate["id"]: candidate["evidence"] for candidate in report["candidates"]}
    # 撤销依赖已保全清单；来源工作树可能已经按正常收尾流程移除。
    evidence = (
        candidates if undo else _evidence(report["docs"], report.get("exclude_rounds", ()))[0]
    )
    if confirmed - evidence.keys():
        raise ValueError("已确认任务的开发证据已缺失")
    for identifier in confirmed:
        if not candidates.get(identifier) or any(
            item not in evidence[identifier] for item in candidates[identifier]
        ):
            raise ValueError(f"开发证据已变更或缺失：{identifier}")
    changes = report["changes"]
    seen = set()
    for change in changes:
        key = change["kind"], change["id"]
        if change["kind"] not in {"jobs", "files"} or key in seen:
            raise ValueError("清单包含非法类型或重复记录")
        seen.add(key)
        if change["before"] != "user" or change["after"] != "development":
            raise ValueError("清单来源方向无效")
        if change["kind"] == "jobs" and (
            change["id"] not in confirmed
            or not change.get("evidence")
            or any(item not in evidence.get(change["id"], []) for item in change["evidence"])
        ):
            raise ValueError(f"开发证据已变更或缺失：{change['id']}")
    return changes


def apply_report(database, report, *, undo=False):
    """以事务应用或撤销清单；引用变化与缺失记录阻断整批操作。"""
    changes = _validate_report(database, report, undo=undo)
    planned_jobs = {c["id"]: c for c in changes if c["kind"] == "jobs"}
    confirmed = set(report["confirmed_jobs"])
    db = _connect(database, write=True)
    try:
        db.execute("BEGIN IMMEDIATE")
        changed = 0
        for change in changes:
            table, identifier = change["kind"], change["id"]
            row = db.execute(f"SELECT origin FROM {table} WHERE id=?", (identifier,)).fetchone()
            if row is None or row["origin"] not in _ORIGINS:
                raise ValueError(f"来源记录缺失或已冲突：{table}/{identifier}")
            if table == "files":
                current_refs = _refs(db, identifier)
                expected_refs = change["references"]
                current_edges = [(r["job"], r["role"]) for r in current_refs]
                expected_edges = [(r["job"], r["role"]) for r in expected_refs]
                if current_edges != expected_edges:
                    raise ValueError(f"素材引用已变更，需重新预览：{identifier}")
                if not any(r["role"] == "outputs" and r["job"] in confirmed for r in current_refs):
                    raise ValueError(f"缺少开发任务的生成引用：{identifier}")
                for actual, baseline in zip(current_refs, expected_refs, strict=True):
                    if actual["job"] not in planned_jobs and actual["origin"] != baseline["origin"]:
                        raise ValueError(f"引用任务来源已变更：{identifier}")
                    if (
                        not undo
                        and actual["job"] not in planned_jobs
                        and actual["origin"] != "development"
                    ):
                        raise ValueError(f"素材仍被用户任务引用：{identifier}")
            destination = change["before"] if undo else change["after"]
            if row["origin"] != destination:
                db.execute(f"UPDATE {table} SET origin=? WHERE id=?", (destination, identifier))
                changed += 1
        db.commit()
        return {"changed": changed, "unchanged": len(changes) - changed, "undo": undo}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--docs", type=Path, action="append")
    parser.add_argument("--confirm-job", action="append", default=[])
    parser.add_argument("--exclude-round", type=int, action="append", default=[])
    parser.add_argument("--report", type=Path, required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--undo", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.apply or args.undo:
            report = json.loads(args.report.read_text())
            result = apply_report(args.database, report, undo=args.undo)
            print(json.dumps(result, ensure_ascii=False))
        else:
            if args.docs is None:
                parser.error("预览需要 --docs")
            report = build_report(
                args.database,
                args.docs,
                confirmed_job_ids=args.confirm_job,
                exclude_rounds=args.exclude_round,
            )
            # 已有清单保留原样，防止误覆盖撤销依据。
            with args.report.open("x") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            print(
                json.dumps(
                    {
                        "changes": len(report["changes"]),
                        "matched_jobs": len(report["matched_jobs"]),
                        "missing_jobs": len(report["missing_jobs"]),
                        "shared_files": len(report["shared_files"]),
                        "errors": len(report["errors"]),
                    },
                    ensure_ascii=False,
                )
            )
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
