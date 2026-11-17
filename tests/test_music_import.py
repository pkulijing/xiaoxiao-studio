import fcntl
import hashlib
import json
import sqlite3
from dataclasses import replace

import pytest

from minimax.mobile_service import MobileService
from minimax.music_import import MusicCaseImport
from tests.test_mobile_music import music as music
from tests.test_mobile_service import setup as setup
from tests.test_music_comparison_api import comparison as comparison
from tests.test_music_comparison_api import complete, write_audio


def target_service(config, fake):
    target = MobileService(replace(config, data_dir=config.data_dir.parent / "target"), fake)
    old = {
        "id": "keep",
        "workflow": "music",
        "music_engine": "heartmula3",
        "prompt": "已有作品",
        "status": "completed",
        "seed": 1,
    }
    target.db.execute(
        "INSERT INTO jobs(id,body,status) VALUES(?,?,?)", ("keep", json.dumps(old), "completed")
    )
    path = target.roots["output"] / "keep/result_00001_.wav"
    path.parent.mkdir()
    write_audio(path)
    item = target._register("output", "keep/result_00001_.wav", 0, 0, "audio/wav", 30, 48000, 2)
    target.db.execute("INSERT INTO refs VALUES(?,?,?)", ("keep", item["id"], "outputs"))
    target.db.commit()
    return target


@pytest.mark.parametrize("legacy", [False, True])
def test_import_preserves_existing_data_and_ratings_and_is_idempotent(comparison, legacy):
    config, fake, source, case = comparison
    identifier = complete(comparison)
    rating = dict.fromkeys(("clarity", "bass", "treble", "separation", "melody", "overall"), 4)
    job = source.get_job(identifier)
    job["music_rating"] = rating
    source._save(job)
    target = target_service(config, fake)
    old_job = tuple(target.db.execute("SELECT * FROM jobs WHERE id='keep'").fetchone())
    old_file = tuple(
        target.db.execute("SELECT * FROM files WHERE path='keep/result_00001_.wav'").fetchone()
    )
    old_settings = [tuple(r) for r in target.db.execute("SELECT * FROM settings")]
    source_name = source.db.execute("SELECT name FROM files WHERE kind='output'").fetchone()[0]
    raw = source.file_path(job["music_source_id"])
    raw_hash = hashlib.sha256(raw.read_bytes()).hexdigest()
    if legacy:
        for table in ("jobs", "files"):
            source.db.execute(f"DROP INDEX {table}_origin")
            source.db.execute(f"ALTER TABLE {table} DROP COLUMN origin")
        source.db.commit()
    importer = MusicCaseImport(config.data_dir, target.config.data_dir, config.comfy_dir)
    source.db.execute("INSERT INTO result_name_counters VALUES(?,?)", ("unrelated-family", 999))
    source.db.commit()
    preview = importer.plan()
    assert preview["jobs"] == 1 and preview["files"] == 2
    assert target.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert not (target.config.data_dir / "music-comparison/case.json").exists()
    result = importer.apply()
    assert result["imported_jobs"] == 1 and result["renamed_downloads"]
    assert (
        target.db.execute(
            "SELECT 1 FROM result_name_counters WHERE family='unrelated-family'"
        ).fetchone()
        is None
    )
    assert tuple(target.db.execute("SELECT * FROM jobs WHERE id='keep'").fetchone()) == old_job
    assert (
        tuple(
            target.db.execute("SELECT * FROM files WHERE path='keep/result_00001_.wav'").fetchone()
        )
        == old_file
    )
    assert [tuple(r) for r in target.db.execute("SELECT * FROM settings")] == old_settings
    imported = target.get_job(identifier)
    assert imported["music_rating"] == rating and imported["origin"] == "user"
    assert hashlib.sha256(raw.read_bytes()).hexdigest() == raw_hash
    assert (
        source.db.execute("SELECT name FROM files WHERE kind='output'").fetchone()[0] == source_name
    )
    assert json.loads((target.config.data_dir / "music-comparison/case.json").read_text()) == case
    imported["music_rating"]["overall"] = 5
    target._save(imported)
    again = importer.apply()
    assert again["already_imported"] is True and again["imported_jobs"] == 0
    assert target.get_job(identifier)["music_rating"]["overall"] == 5
    assert target.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 2
    target.close()


def test_apply_refuses_running_service_and_same_database(comparison, tmp_path):
    config, fake, _, _ = comparison
    complete(comparison)
    target = target_service(config, fake)
    importer = MusicCaseImport(config.data_dir, target.config.data_dir, config.comfy_dir)
    with (target.config.data_dir / "server.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="停止"):
            importer.apply()
    alias = tmp_path / "alias"
    alias.mkdir()
    (alias / "mobile.sqlite3").symlink_to(config.data_dir / "mobile.sqlite3")
    with pytest.raises(ValueError, match="同一"):
        MusicCaseImport(config.data_dir, alias, config.comfy_dir).plan()
    assert target.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    target.close()


def test_conflict_or_database_failure_does_not_leave_partial_import(comparison):
    config, fake, source, _ = comparison
    identifier = complete(comparison)
    target = target_service(config, fake)
    importer = MusicCaseImport(config.data_dir, target.config.data_dir, config.comfy_dir)
    target.db.execute(
        "INSERT INTO jobs(id,body,status) VALUES(?,?,?)",
        (identifier, json.dumps({"id": identifier, "workflow": "moss"}), "completed"),
    )
    target.db.commit()
    with pytest.raises(ValueError, match="冲突"):
        importer.apply()
    target.db.execute("DELETE FROM jobs WHERE id=?", (identifier,))
    target.db.executescript("""
        CREATE TABLE music_imports(case_id TEXT PRIMARY KEY, manifest TEXT NOT NULL);
        CREATE TRIGGER reject_import BEFORE INSERT ON music_imports
        BEGIN SELECT RAISE(ABORT,'fixture failure'); END;
    """)
    with pytest.raises(sqlite3.IntegrityError, match="fixture failure"):
        importer.apply()
    assert target.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert target.db.execute("SELECT count(*) FROM files").fetchone()[0] == 1
    assert not (target.config.data_dir / "music-comparison/case.json").exists()
    assert source.get_job(identifier)["status"] == "completed"
    target.close()
