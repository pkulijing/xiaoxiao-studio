import hashlib
import importlib.util
import json
import threading
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "audio_download", Path(__file__).parents[1] / "scripts/download_audio_file.py"
)


def test_range_response_must_match_requested_offsets():
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.validate_range(206, "bytes 4-7/12", 4, 7, 12)
    for status, header in [(200, None), (206, "bytes 0-3/12"), (206, "bytes 4-7/13")]:
        with pytest.raises(ValueError):
            module.validate_range(status, header, 4, 7, 12)


def test_same_target_concurrent_download_cannot_replace_verified_assembly(tmp_path, monkeypatch):
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    content = b"abcdefgh"
    checksum = hashlib.sha256(content).hexdigest()
    target = tmp_path / "model.bin"
    chunks = tmp_path / "model.bin.chunks"
    chunks.mkdir()
    (chunks / "manifest.json").write_text(json.dumps({"size": 8, "sha256": checksum, "chunk": 8}))
    (chunks / "000000.part").write_bytes(content)
    verified, release = threading.Event(), threading.Event()
    errors = []
    digest = module.digest

    def pause_after_verification(path):
        result = digest(path)
        if threading.current_thread().name == "first-download" and path.name == "complete":
            verified.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(module, "digest", pause_after_verification)

    def first():
        try:
            module.download("unused-cached-url", target, 8, checksum, workers=1, chunk=8)
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=first, name="first-download", daemon=True)
    thread.start()
    try:
        assert verified.wait(5)
        with pytest.raises(RuntimeError, match="正在下载"):
            module.download("unused-cached-url", target, 8, checksum, workers=1, chunk=8)
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and not errors
    assert target.read_bytes() == content
