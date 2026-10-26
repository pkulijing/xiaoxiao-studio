"""模型准备使用内存 HTTP 和临时文件；不访问真实网络、HOME 或模型目录。"""

import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prepare_swap_models.py"
spec = importlib.util.spec_from_file_location("prepare_swap_models", SCRIPT)
sut = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sut)


def resource(data, path="models/test.bin", **extra):
    return {
        "url": "https://example.invalid/model",
        "path": path,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        **extra,
    }


@pytest.fixture
def network(monkeypatch):
    calls = []

    def respond(url, timeout):
        calls.append(url)
        return io.BytesIO(b"model")

    monkeypatch.setattr(sut.urllib.request, "urlopen", respond)
    return calls


def test_download_and_verified_skip(tmp_path, network):
    prep = sut.ModelPreparer(tmp_path)
    item = resource(b"model")
    prep.prepare(item)
    prep.prepare(item)
    assert (tmp_path / item["path"]).read_bytes() == b"model"
    assert len(network) == 1
    assert not list(tmp_path.rglob("*.part"))


def test_bad_existing_file_is_preserved(tmp_path, network):
    target = tmp_path / "models/test.bin"
    target.parent.mkdir()
    target.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="校验"):
        sut.ModelPreparer(tmp_path).prepare(resource(b"model"))
    assert target.read_bytes() == b"wrong"
    assert network == []


def test_bad_download_removed(tmp_path, network):
    with pytest.raises(ValueError, match="校验"):
        sut.ModelPreparer(tmp_path).prepare(resource(b"other"))
    assert not (tmp_path / "models/test.bin").exists()
    assert not list(tmp_path.rglob("*.part"))


def test_interrupted_download_removed(tmp_path, monkeypatch):
    class Broken(io.BytesIO):
        def read(self, size=-1):
            raise OSError("interrupted")

    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: Broken())
    with pytest.raises(OSError, match="interrupted"):
        sut.ModelPreparer(tmp_path).prepare(resource(b"model"))
    assert not list(tmp_path.rglob("*.part"))


def make_zip(name):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(name, b"weights")
    return output.getvalue()


def test_zip_extract_and_repeat_without_network(tmp_path, monkeypatch):
    data = make_zip("face.onnx")
    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(data))
    item = resource(data, "models/face.zip", extract_to="models/faces")
    prep = sut.ModelPreparer(tmp_path)
    prep.prepare(item)
    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("network"))
    prep.prepare(item)
    assert (tmp_path / "models/faces/face.onnx").read_bytes() == b"weights"
    assert (tmp_path / "models/face.zip").read_bytes() == data
    (tmp_path / "models/faces/face.onnx").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="校验"):
        prep.prepare(item)


@pytest.mark.parametrize("name", ["../escape", "/escape", "dir/../../escape"])
def test_zip_path_escape_rejected(tmp_path, monkeypatch, name):
    data = make_zip(name)
    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(data))
    with pytest.raises(ValueError, match="路径"):
        sut.ModelPreparer(tmp_path).prepare(
            resource(data, "models/face.zip", extract_to="models/faces")
        )
    assert not (tmp_path / "models/faces").exists()


def test_main_resolves_main_checkout(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([resource(b"model")]))
    monkeypatch.setattr(sut, "main_checkout", lambda start: tmp_path / "main")
    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b"model"))
    assert sut.main(["--manifest", str(manifest)]) == 0
    assert (tmp_path / "main/models/test.bin").exists()


def test_wrong_size_rejected_even_when_sha_matches(tmp_path, network):
    item = resource(b"model")
    item["size"] += 1
    with pytest.raises(ValueError, match="校验"):
        sut.ModelPreparer(tmp_path).prepare(item)
    assert not (tmp_path / "models/test.bin").exists()


def test_existing_partial_is_not_overwritten(tmp_path, network):
    target = tmp_path / "models/test.bin.part"
    target.parent.mkdir()
    target.write_bytes(b"in progress")
    with pytest.raises(FileExistsError):
        sut.ModelPreparer(tmp_path).prepare(resource(b"model"))
    assert target.read_bytes() == b"in progress"
    assert network == []


def test_zip_symlink_rejected(tmp_path, monkeypatch):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        member = zipfile.ZipInfo("escape")
        member.create_system = 3
        member.external_attr = 0o120777 << 16
        archive.writestr(member, "../../outside")
    data = output.getvalue()
    monkeypatch.setattr(sut.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(data))
    with pytest.raises(ValueError, match="路径"):
        sut.ModelPreparer(tmp_path).prepare(
            resource(data, "models/face.zip", extract_to="models/faces")
        )
    assert not (tmp_path / "models/faces").exists()
