"""独立 worker 的每次任务均设置当前尺寸，并在失败后恢复共享配置。"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_native_size_switch_and_restore_even_after_failure():
    path = Path(__file__).resolve().parents[1] / "scripts/lip_sync_worker.py"
    spec = importlib.util.spec_from_file_location("worker_shapes", path)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    engine = object.__new__(worker.FlashHeadEngine)
    engine.models = Path("/models")
    engine.infer_params = {"width": 512, "height": 512, "frame_num": 33}
    seen = []

    def generate(args):
        seen.append((engine.infer_params["width"], engine.infer_params["height"]))
        assert args.use_face_crop is False
        if args.save_file == "fail.mp4":
            raise RuntimeError("native failure")

    engine.native = SimpleNamespace(generate=generate)
    request = {"image": "source.png", "audio": "speech.wav", "output": "ok.mp4"}
    for size in [(1024, 576), (576, 1024), (512, 512), (1024, 576)]:
        engine.generate(request, *size)
        assert engine.infer_params == {"width": 512, "height": 512, "frame_num": 33}
    with pytest.raises(RuntimeError, match="native failure"):
        engine.generate({**request, "output": "fail.mp4"}, 576, 1024)
    assert engine.infer_params == {"width": 512, "height": 512, "frame_num": 33}
    assert seen == [(1024, 576), (576, 1024), (512, 512), (1024, 576), (576, 1024)]
