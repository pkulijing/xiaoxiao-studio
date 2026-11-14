import fcntl
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "docs/25-H3分段长视频/assets/import_qa_jobs.py"


@pytest.fixture
def fixture(tmp_path):
    source, target = tmp_path / "qa/state.db", tmp_path / "prod/state.db"
    schema = """
        CREATE TABLE jobs(id TEXT PRIMARY KEY,body TEXT,status TEXT,hidden INTEGER,delete_outputs_pending INTEGER);
        CREATE TABLE files(id TEXT PRIMARY KEY,kind TEXT,path TEXT UNIQUE,deleted INTEGER);
        CREATE TABLE refs(job TEXT,file TEXT,role TEXT,UNIQUE(job,file,role));
        CREATE TABLE settings(key TEXT,value TEXT);
        CREATE TABLE sessions(token TEXT);
    """
    for path, marker in ((source, "qa-only"), (target, "keep-production")):
        path.parent.mkdir()
        with sqlite3.connect(path) as db:
            db.executescript(schema)
            db.execute("INSERT INTO settings VALUES('password',?)", (marker,))
            db.execute("INSERT INTO sessions VALUES(?)", (marker,))
    media = tmp_path / "comfy"
    for kind, path in (
        ("input", "picture.png"),
        ("output", "sample/result.mp4"),
        ("output", "sample/tail.png"),
    ):
        file = media / kind / "minimax-mobile" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"fixture")
    body = {
        "id": "sample",
        "status": "completed",
        "workflow": "long_video",
        "final_id": "video",
        "segments": [{"video_path": "sample/result.mp4", "tail_path": "sample/tail.png"}],
    }
    with sqlite3.connect(source) as db:
        db.execute("INSERT INTO jobs VALUES(?,?,?,0,0)", ("sample", json.dumps(body), "completed"))
        db.executemany(
            "INSERT INTO files VALUES(?,?,?,0)",
            [("picture", "input", "picture.png"), ("video", "output", "sample/result.mp4")],
        )
        db.executemany(
            "INSERT INTO refs VALUES(?,?,?)",
            [("sample", "picture", "inputs"), ("sample", "video", "outputs")],
        )
    spec = importlib.util.spec_from_file_location("round25_import", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.import_jobs, source, target, media


def test_import_is_atomic_idempotent_and_preserves_auth(fixture, tmp_path):
    run, source, target, media = fixture
    result = run(source, target, ["sample"], media, tmp_path / "before.sqlite3")
    assert result["jobs_inserted"] == 1 and result["files_inserted"] == 2
    result = run(source, target, ["sample"], media, tmp_path / "before-second.sqlite3")
    assert result["jobs_inserted"] == result["files_inserted"] == 0
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM refs").fetchone()[0] == 2
        assert db.execute("SELECT value FROM settings").fetchone()[0] == "keep-production"
        assert db.execute("SELECT token FROM sessions").fetchone()[0] == "keep-production"
    with sqlite3.connect(tmp_path / "before.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


@pytest.mark.parametrize(
    "case", ["missing_media", "active_source", "active_target", "collision", "missing_job"]
)
def test_rejection_leaves_target_untouched(fixture, tmp_path, case):
    run, source, target, media = fixture
    if case == "missing_media":
        (media / "output/minimax-mobile/sample/tail.png").unlink()
    elif case == "active_source":
        with sqlite3.connect(source) as db:
            db.execute("UPDATE jobs SET status='running'")
    elif case == "active_target":
        with sqlite3.connect(target) as db:
            db.execute("INSERT INTO jobs VALUES('other','{}','queued',0,0)")
    elif case == "collision":
        with sqlite3.connect(target) as db:
            db.execute("INSERT INTO files VALUES('foreign','output','sample/result.mp4',0)")
    with sqlite3.connect(target) as db:
        before = {
            table: db.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("jobs", "files", "refs", "sessions", "settings")
        }
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        run(
            source,
            target,
            ["absent" if case == "missing_job" else "sample"],
            media,
            tmp_path / "backup.sqlite3",
        )
    with sqlite3.connect(target) as db:
        assert before == {
            table: db.execute(f"SELECT * FROM {table}").fetchall() for table in before
        }


def test_running_server_lock_rejects_import(fixture, tmp_path):
    run, source, target, media = fixture
    with (target.parent / "server.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="停止"):
            run(source, target, ["sample"], media, tmp_path / "backup.sqlite3")


def test_integrity_failure_rolls_back_before_commit(fixture, tmp_path, monkeypatch):
    run, source, target, media = fixture
    original = sqlite3.connect

    class BrokenIntegrity(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql == "PRAGMA integrity_check":

                class Invalid:
                    def fetchone(self):
                        return ("simulated failure",)

                return Invalid()
            return super().execute(sql, *args, **kwargs)

    def connect(path, *args, **kwargs):
        if str(path).startswith(target.resolve().as_uri()):
            kwargs["factory"] = BrokenIntegrity
        return original(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(ValueError, match="完整性"):
        run(source, target, ["sample"], media, tmp_path / "before.sqlite3")
    with original(target) as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
