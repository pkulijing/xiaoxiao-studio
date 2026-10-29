"""验证固定对照契约；不请求网络或 GPU。"""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("moss_benchmark", ROOT / "scripts/moss_benchmark.py")
sut = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sut)


def test_prompt_layout_and_graph_contract():
    prompt = (
        (ROOT / "docs/6-MOSS本地指令遵循对照/PROMPT.md")
        .read_text()
        .split("## 完整提示词\n\n")[1]
        .split("\n\n##")[0]
    )
    assert prompt == sut.PROMPT
    layout = sut.build_layout()
    assert layout["summary"]["caption"] == prompt
    assert layout["bbox_format"] == "yxyx"
    assert layout["bbox_coord_space"] == "abs_centralized"
    assert len(layout["items"]) == 9
    for item in layout["items"]:
        y1, x1, y2, x2 = item["bbox"]
        assert -512 <= y1 < y2 <= 512
        assert -512 <= x1 < x2 <= 512
    assert [x["text"] for x in layout["items"] if "text" in x] == [
        "周末读书会",
        "时间：周六下午三点\n地点：城市图书馆",
    ]
    for seed in (42, 123, 2026):
        a = sut.build_graph("A", seed, "test")
        b = sut.build_graph("B", seed, "test")
        assert a["4"]["inputs"]["text"] == prompt
        assert json.loads(b["4"]["inputs"]["text"]) == layout
        b["4"]["inputs"]["text"] = prompt
        assert a == b
        assert a["7"]["inputs"]["seed"] == seed
        assert a["7"]["inputs"]["steps"] == 25
        assert a["7"]["inputs"]["cfg"] == 2.5
        assert a["7"]["inputs"]["sampler_name"] == "er_sde"
        assert a["6"]["inputs"] == {"width": 1024, "height": 1024, "batch_size": 1}
        assert a["2"]["inputs"]["clip_name"] == "qwen3.5_9b_int8_convrot.safetensors"
        c = sut.build_graph("C", seed, "test")
        assert c["7"]["inputs"]["steps"] == 8
        assert c["7"]["inputs"]["cfg"] == 1
        assert c["7"]["inputs"]["sampler_name"] == "res_multistep"
        assert c["11"]["inputs"]["shift"] == 3


class FakeClient:
    def __init__(self, histories):
        self.histories = iter(histories)
        self.calls = []

    def json(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == "/prompt":
            return {"prompt_id": "p1", "node_errors": {}}
        return next(self.histories)

    def binary(self, path):
        return b"image fixture"


def test_runner_happy_path_and_no_overwrite(tmp_path):
    history = {
        "p1": {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {
                "9": {"images": [{"filename": "x.png", "subfolder": "", "type": "output"}]}
            },
        }
    }
    client = FakeClient([{}, history])
    times = iter([0, 1, 2, 3, 4])
    runner = sut.BenchmarkRunner(client, tmp_path, clock=lambda: next(times), sleep=lambda _: None)
    result = runner.run("A", 42, "fixed")
    assert result["status"] == "success"
    assert result["sampling_seconds"] is None
    assert (tmp_path / "fixed/images/000-x.png").read_bytes() == b"image fixture"
    assert (tmp_path / "fixed/request.json").exists()
    assert (tmp_path / "fixed/history.json").exists()
    with pytest.raises(FileExistsError):
        runner.run("A", 42, "fixed")


def test_execution_error_never_success(tmp_path):
    history = {
        "p1": {
            "status": {
                "completed": True,
                "status_str": "error",
                "messages": [["execution_error", {"exception_message": "OOM"}]],
            },
            "outputs": {},
        }
    }
    runner = sut.BenchmarkRunner(
        FakeClient([history]), tmp_path, clock=lambda: 0, sleep=lambda _: None
    )
    result = runner.run("B", 123, "failure")
    assert result["status"] == "failed"
    assert "OOM" in (tmp_path / "failure/history.json").read_text()
    assert (tmp_path / "failure/result.json").exists()


def test_submission_body_error_never_success(tmp_path):
    class Rejected(FakeClient):
        def json(self, method, path, payload=None):
            return {"error": {"message": "invalid graph"}, "node_errors": {"2": "bad"}}

    result = sut.BenchmarkRunner(Rejected([]), tmp_path, clock=lambda: 0).run("A", 42, "rejected")
    assert result["status"] == "failed"
    assert "invalid graph" in (tmp_path / "rejected/submission.json").read_text()


def test_timeout_is_recorded_and_does_not_resubmit(tmp_path):
    client = FakeClient([{}])
    ticks = iter([0, 1, 2, 3])
    runner = sut.BenchmarkRunner(client, tmp_path, clock=lambda: next(ticks), timeout=1)
    result = runner.run("A", 2026, "timeout")
    assert result["status"] == "failed"
    assert "可能仍在执行" in result["error"]
    assert len([call for call in client.calls if call[1] == "/prompt"]) == 1


def test_completed_without_image_is_failure(tmp_path):
    history = {"p1": {"status": {"completed": True, "status_str": "success"}, "outputs": {}}}
    runner = sut.BenchmarkRunner(FakeClient([history]), tmp_path, clock=lambda: 0)
    assert runner.run("C", 42, "empty")["status"] == "failed"


def test_bypasses_slg_and_no_prompt_enhancer():
    graph = sut.build_graph("A", 42, "test")
    assert graph["7"]["inputs"]["model"] == ["1", 0]
    assert all(
        node["class_type"] not in ("SkipLayerGuidanceDiTSimple", "TextGenerate")
        for node in graph.values()
    )
    graph = sut.build_graph("B", 42, "tiled", text_device="cpu", tiled=True)
    assert graph["2"]["inputs"]["device"] == "cpu"
    assert graph["8"]["class_type"] == "VAEDecodeTiled"


def test_actual_newlines_in_prompt_and_layout():
    layout = sut.build_layout()
    paper = layout["items"][-1]["text"]
    assert paper.splitlines() == ["时间：周六下午三点", "地点：城市图书馆"]
    assert r"\n" not in paper
    assert r"\n" not in sut.PROMPT
    assert "时间：周六下午三点\n地点：城市图书馆" in sut.PROMPT
    source = (ROOT / "docs/6-MOSS本地指令遵循对照/PROMPT.md").read_text()
    assert "时间：周六下午三点\n地点：城市图书馆" in source


def test_cancel_event_stops_polling_without_cancelling_server(tmp_path):
    import threading

    event = threading.Event()

    class CancelClient(FakeClient):
        def json(self, method, path, payload=None):
            response = super().json(method, path, payload)
            if path.startswith("/history/"):
                event.set()
            return response

    client = CancelClient([{}])
    runner = sut.BenchmarkRunner(client, tmp_path, clock=lambda: 0)
    result = runner.run("A", 42, "cancelled", cancel_event=event)
    assert result["status"] == "cancelled"
    assert [path for _, path, _ in client.calls] == ["/prompt", "/history/p1"]
    assert (tmp_path / "cancelled/result.json").exists()
