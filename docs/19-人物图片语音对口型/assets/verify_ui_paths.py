"""用 MuseTalk 隔离解释器运行，验证仓库外启动时的真实 Gradio 文件返回规则。"""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gradio as gr
from gradio.context import LocalContext
from gradio.processing_utils import _check_allowed

root = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("lip_sync_cli", root / "scripts/lip_sync.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
folder = Path(__file__).parent / "results"
video = folder / "official/video.mp4"
assert video.is_file()


def launch(ui, **kwargs):
    LocalContext.blocks.set(
        SimpleNamespace(
            has_launched=True,
            allowed_paths=kwargs.get("allowed_paths", []),
            blocked_paths=[],
        )
    )
    _check_allowed(str(video), False)
    return ui


os.chdir("/tmp")
with patch.object(gr.Blocks, "launch", launch):
    cli.main(["--serve", "--output", str(folder)])
print("outside-cwd Gradio output allowed")
