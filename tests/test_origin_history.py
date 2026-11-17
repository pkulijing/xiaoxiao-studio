"""历史开发证据必须匹配实际任务，且来源调整可撤销。"""

import json
import shutil
import sqlite3

import pytest

from minimax.origin_history import apply_report, build_report, main


@pytest.fixture
def history(tmp_path):
    database = tmp_path / "mobile.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE jobs(id TEXT PRIMARY KEY, body TEXT, origin TEXT DEFAULT 'user');
            CREATE TABLE files(id TEXT PRIMARY KEY, kind TEXT, origin TEXT DEFAULT 'user');
            CREATE TABLE refs(job TEXT, file TEXT, role TEXT);
        """)
        for identifier in ("dev", "also-dev", "user", "unknown"):
            db.execute("INSERT INTO jobs(id,body) VALUES(?,?)", (identifier, "{}"))
        for identifier, kind in (
            ("result", "output"),
            ("shared", "output"),
            ("input", "input"),
            ("unrelated", "output"),
        ):
            db.execute("INSERT INTO files(id,kind) VALUES(?,?)", (identifier, kind))
        db.executemany(
            "INSERT INTO refs VALUES(?,?,?)",
            [
                ("dev", "result", "outputs"),
                ("dev", "shared", "outputs"),
                ("user", "shared", "inputs"),
                ("dev", "input", "inputs"),
            ],
        )
    docs = tmp_path / "docs"
    assets = docs / "41-验收" / "assets"
    assets.mkdir(parents=True)
    return database, docs, assets


def write_report(path, body):
    path.write_text(json.dumps(body, ensure_ascii=False))


def origins(database, table):
    with sqlite3.connect(database) as db:
        return dict(db.execute(f"SELECT id,origin FROM {table}"))


def confirmed_report(database, docs, ids=("dev",)):
    return build_report(database, docs, confirmed_job_ids=ids)


def test_preview_only_uses_explicit_task_evidence_and_never_moves_inputs(history):
    database, docs, assets = history
    write_report(
        assets / "verification.json",
        {
            "job_id": "dev",
            "file_id": "input",
            "source": {"job_id": "user"},
            "reference": {"job_id": "unknown"},
            "source_job_id": "user",
            "inputs": [{"job_id": "unknown"}],
            "cases": [{"job_id": "missing"}, {"job_id": "dev"}],
        },
    )
    preview = build_report(database, docs)
    assert preview["changes"] == []
    assert [item["id"] for item in preview["candidates"]] == ["dev"]
    report = confirmed_report(database, docs)
    assert [(c["kind"], c["id"]) for c in report["changes"]] == [
        ("jobs", "dev"),
        ("files", "result"),
    ]
    assert report["missing_jobs"] == ["missing"]
    assert [item["id"] for item in report["shared_files"]] == ["shared"]
    assert len(report["changes"][0]["evidence"]) == 2
    assert set(origins(database, "jobs").values()) == {"user"}
    assert set(origins(database, "files").values()) == {"user"}


def test_complete_task_objects_supported_but_arbitrary_ids_are_not(history):
    database, docs, assets = history
    write_report(
        assets / "website.json",
        {
            "jobs": [{"id": "dev", "workflow": "tts", "status": "completed", "outputs": []}],
            "cases": [{"id": "also-dev", "prompt": "test", "seed": 1, "output": {"id": "result"}}],
            "arbitrary": {"id": "user"},
            "file_id": "unrelated",
        },
    )
    report = confirmed_report(database, docs, ids=("dev", "also-dev"))
    assert {c["id"] for c in report["changes"] if c["kind"] == "jobs"} == {"dev", "also-dev"}
    assert "unrelated" not in {c["id"] for c in report["changes"]}


def test_apply_is_idempotent_and_undo_restores_only_changed_origins(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    assert apply_report(database, report)["changed"] == 2
    assert apply_report(database, report)["changed"] == 0
    assert origins(database, "jobs")["dev"] == "development"
    assert origins(database, "files") == {
        "result": "development",
        "shared": "user",
        "input": "user",
        "unrelated": "user",
    }
    assert apply_report(database, report, undo=True)["changed"] == 2
    assert apply_report(database, report, undo=True)["changed"] == 0
    assert set(origins(database, "jobs").values()) == {"user"}


def test_shared_development_output_moves_when_all_referrers_are_in_batch(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev", "nested": {"task_id": "user"}})
    report = confirmed_report(database, docs, ids=("dev", "user"))
    assert {c["id"] for c in report["changes"] if c["kind"] == "files"} == {"result", "shared"}


def test_new_user_reference_between_preview_and_apply_rejects_entire_batch(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO refs VALUES('user','result','inputs')")
    with pytest.raises(ValueError, match="引用"):
        apply_report(database, report)
    assert set(origins(database, "jobs").values()) == {"user"}
    assert set(origins(database, "files").values()) == {"user"}


def test_undo_refuses_to_overwrite_new_reference_and_keeps_transaction_atomic(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    apply_report(database, report)
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO jobs VALUES('later','{}','development')")
        db.execute("INSERT INTO refs VALUES('later','result','inputs')")
    with pytest.raises(ValueError, match="引用"):
        apply_report(database, report, undo=True)
    assert origins(database, "jobs")["dev"] == "development"
    assert origins(database, "files")["result"] == "development"


def test_report_bound_to_database_and_schema_required(history, tmp_path):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    other = tmp_path / "other.sqlite3"
    other.write_bytes(database.read_bytes())
    with pytest.raises(ValueError, match="数据库"):
        apply_report(other, report)
    with sqlite3.connect(database) as db:
        db.execute("ALTER TABLE jobs DROP COLUMN origin")
    with pytest.raises(ValueError, match="来源"):
        build_report(database, docs)


def test_bad_evidence_reported_and_non_numbered_or_non_assets_docs_ignored(history):
    database, docs, assets = history
    (assets / "broken.json").write_text("broken")
    write_report(docs / "41-验收" / "prompt.json", {"job_id": "user"})
    design = docs / "design" / "assets"
    design.mkdir(parents=True)
    write_report(design / "test.json", {"job_id": "unknown"})
    report = build_report(database, docs)
    assert report["changes"] == []
    assert len(report["errors"]) == 1
    assert "broken.json" in report["errors"][0]["path"]


def test_cli_previews_then_applies_and_undoes_same_report(history, capsys):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report_path = docs.parent / "origin-report.json"
    args = [
        "--database",
        str(database),
        "--docs",
        str(docs),
        "--report",
        str(report_path),
        "--confirm-job",
        "dev",
    ]
    assert main(args) == 0
    report = json.loads(report_path.read_text())
    assert report["database"] == str(database.resolve())
    assert origins(database, "jobs")["dev"] == "user"
    assert main([*args, "--apply"]) == 0
    assert origins(database, "jobs")["dev"] == "development"
    assert main([*args, "--undo"]) == 0
    assert origins(database, "jobs")["dev"] == "user"
    assert "changed" in capsys.readouterr().out


def test_missing_database_is_not_created(history):
    _, docs, _ = history
    missing = docs.parent / "missing.sqlite3"
    with pytest.raises((OSError, ValueError, sqlite3.OperationalError)):
        build_report(missing, docs)
    assert not missing.exists()


def test_multiple_doc_roots_and_excluded_round_are_explicit(history, tmp_path):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    other_docs = tmp_path / "other" / "docs"
    other_assets = other_docs / "43-验收" / "assets"
    other_assets.mkdir(parents=True)
    write_report(other_assets / "test.json", {"job_id": "also-dev"})
    ignored = other_docs / "46-验收" / "assets"
    ignored.mkdir(parents=True)
    write_report(ignored / "test.json", {"job_id": "user"})
    report = build_report(database, [docs, other_docs], exclude_rounds={46})
    assert [item["id"] for item in report["candidates"]] == ["also-dev", "dev"]
    assert report["changes"] == []


def test_confirmed_development_task_with_unclassified_output_is_supported(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    with sqlite3.connect(database) as db:
        db.execute("UPDATE jobs SET origin='development' WHERE id='dev'")
    report = confirmed_report(database, docs)
    assert [(c["kind"], c["id"]) for c in report["changes"]] == [("files", "result")]
    assert apply_report(database, report)["changed"] == 1


def test_audit_copy_report_cannot_be_applied(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    report["preview_only"] = True
    with pytest.raises(ValueError, match="只读审计"):
        apply_report(database, report)


def test_file_only_report_still_verifies_original_creation_evidence(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    with sqlite3.connect(database) as db:
        db.execute("UPDATE jobs SET origin='development' WHERE id='dev'")
    report = confirmed_report(database, docs)
    write_report(assets / "test.json", {"job_id": "dev", "changed": True})
    with pytest.raises(ValueError, match="证据"):
        apply_report(database, report)


def test_undo_uses_preserved_report_when_source_worktree_is_cleaned(history):
    database, docs, assets = history
    write_report(assets / "test.json", {"job_id": "dev"})
    report = confirmed_report(database, docs)
    apply_report(database, report)
    shutil.rmtree(docs)
    assert apply_report(database, report, undo=True)["changed"] == 2
    assert origins(database, "jobs")["dev"] == "user"
