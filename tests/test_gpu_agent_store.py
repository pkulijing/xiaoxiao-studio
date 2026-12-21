"""Tests for GpuAgentStore blob LRU cache, pins, job persistence, and staging."""

import hashlib
from uuid import uuid4

import pytest

from minimax.gpu_agent_store import GpuAgentStore


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_blob_put_dedupe_mismatch_and_size_limit(tmp_path):
    store = GpuAgentStore(tmp_path / "state", tmp_path / "comfy", blob_max_bytes=1024)
    data = b"hello world"
    digest = _sha(data)

    assert not store.has_blob(digest)
    assert store.put_blob_stream(digest, [data[:5], data[5:]]) == len(data)
    assert store.has_blob(digest)
    assert store.blob_path(digest).read_bytes() == data

    with pytest.raises(ValueError, match="SHA256"):
        store.put_blob_stream(_sha(b"other"), [b"mismatch"])

    with pytest.raises(ValueError, match="上限"):
        store.put_blob_stream(_sha(b"123456"), [b"123456"], max_bytes=4)


def test_blob_lru_eviction_respects_pinned_blobs(tmp_path):
    now = [100.0]
    store = GpuAgentStore(
        tmp_path / "state",
        tmp_path / "comfy",
        blob_max_bytes=20,
        clock=lambda: now[0],
    )
    a, b, c = b"a" * 10, b"b" * 10, b"c" * 10
    da, db, dc = _sha(a), _sha(b), _sha(c)

    store.put_blob_stream(da, [a])
    now[0] = 101.0
    store.put_blob_stream(db, [b])

    # Pin oldest blob `a` so `b` is evicted instead when `c` arrives.
    task_id = str(uuid4())
    store.pin(task_id, [da])
    now[0] = 102.0
    store.put_blob_stream(dc, [c])

    assert (store.blobs_dir / da).is_file()
    assert not (store.blobs_dir / db).is_file()
    assert (store.blobs_dir / dc).is_file()

    store.unpin(task_id)
    now[0] = 103.0
    d = b"d" * 10
    dd = _sha(d)
    store.put_blob_stream(dd, [d])
    assert not (store.blobs_dir / da).is_file()
    assert (store.blobs_dir / dd).is_file()


def test_job_staging_cleanup_and_ttl_prune(tmp_path):
    now = [1000.0]
    store = GpuAgentStore(tmp_path / "state", tmp_path / "comfy", clock=lambda: now[0])
    blob = b"img-bytes"
    digest = _sha(blob)
    store.put_blob_stream(digest, [blob])

    task_id = str(uuid4())
    staged = store.stage_blob(task_id, digest, "in_target.png")
    assert staged.read_bytes() == blob
    assert staged.is_relative_to(tmp_path / "comfy" / "input" / "minimax-agent" / task_id)

    out_dir = store.output_dir(task_id)
    out_dir.mkdir(parents=True)
    artifact = out_dir / "result_00001.png"
    artifact.write_bytes(b"out")
    assert store.artifact_path(task_id, "result_00001.png") == artifact

    store.save_job({"task_id": task_id, "status": "completed", "updated_at_epoch": 1000.0})
    assert store.prune_expired(max_age_seconds=500) == []
    now[0] = 1600.0
    assert store.prune_expired(max_age_seconds=500) == [task_id]
    assert not staged.exists()
    assert not artifact.exists()
    with pytest.raises(KeyError):
        store.load_job(task_id)


def test_commit_blob_file_validates_digest(tmp_path):
    store = GpuAgentStore(tmp_path / "state", tmp_path / "comfy")
    temp = store.blobs_dir / ".upload-test"
    temp.write_bytes(b"payload")
    with pytest.raises(ValueError, match="SHA256"):
        store.commit_blob_file(_sha(b"wrong"), temp)
    assert not temp.exists()

    temp.write_bytes(b"payload")
    assert store.commit_blob_file(_sha(b"payload"), temp) == 7
    assert store.has_blob(_sha(b"payload"))
