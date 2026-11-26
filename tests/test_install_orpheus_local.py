import importlib.util
import json
from pathlib import Path

import pytest

from minimax.orpheus import NODE_REVISION


def test_installer_is_idempotent_and_preserves_unrecognized_edits(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "install_orpheus", Path(__file__).parents[1] / "scripts/install_orpheus_local.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    project, code = tmp_path / "project", tmp_path / "code"
    node = project / "third_party/ComfyUI/custom_nodes/ComfyUI-Orpheus-TTS"
    node.mkdir(parents=True)
    (code / "configs/comfy_nodes").mkdir(parents=True)
    (code / "src/minimax").mkdir(parents=True)
    (code / "configs/comfy_nodes/orpheus_local.py").write_text("# adapter\n")
    (code / "src/minimax/orpheus.py").write_text("# helper\n")
    originals = {
        "tts_nodes.py": 'try:\n    # Download nltk data\n    nltk.download("punkt")\n    IMPORTS_SUCCESSFUL = True\nexcept ImportError:\n    pass\n',
        "__init__.py": '# Try to set up Hugging Face authentication\nlogin()\n"""Nodes"""\n',
        "requirements.txt": "torch\nsnac==0.1.0\n",
    }
    for name, source in originals.items():
        (node / name).write_text(source)

    def git(argv, **kwargs):
        if argv[-1] == "HEAD":
            return NODE_REVISION + "\n"
        return originals[argv[-1].split(":")[-1]].encode()

    monkeypatch.setattr(installer.subprocess, "check_output", git)
    monkeypatch.setattr(installer, "local_paths", lambda *args: None)
    monkeypatch.setattr(installer, "model_paths", lambda root: (root / "model", root / "codec"))
    first = installer.install(project, code)
    assert installer.install(project, code) == first
    assert "nltk.download" not in (node / "tts_nodes.py").read_text()
    assert "login()" not in (node / "__init__.py").read_text()
    assert (node / "requirements.txt").read_text() == "torch\nsnac==1.2.1\n"
    assert json.loads((node / ".minimax-local.json").read_text()) == first
    target = node / "_minimax_adapter.py"
    target.write_text("# unrelated edits\n")
    before = {p.name: p.read_bytes() for p in node.iterdir()}
    with pytest.raises(ValueError, match="未知修改"):
        installer.install(project, code)
    assert {p.name: p.read_bytes() for p in node.iterdir()} == before
