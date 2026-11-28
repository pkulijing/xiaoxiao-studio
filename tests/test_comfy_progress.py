import asyncio
import json

import pytest

from minimax.comfy_progress import ComfyProgress


@pytest.mark.parametrize("workflow", ["long_video", "video_head_swap"])
def test_long_video_progress_uses_current_segment_identity(workflow):
    progress = ComfyProgress("http://127.0.0.1:8188", clock=lambda: 0)
    progress.set_connected(True)
    progress.consume(
        {
            "type": "progress",
            "data": {"prompt_id": "segment-two", "node": "14", "value": 7, "max": 20},
        }
    )
    parent = job(
        workflow=workflow,
        current_index=1,
        segments=[{"backend_id": "segment-one"}, {"backend_id": "segment-two"}],
    )
    snapshot = progress.snapshot(parent)
    assert snapshot["value"] == 7 and snapshot["max"] == 20
    assert snapshot["phase"] == "sampling"
    assert snapshot["connection"] == "connected"


def job(**kwargs):
    return {
        "id": "test-job",
        "status": "running",
        "workflow": "i2v",
        "hidden": False,
        "graph": {
            "14": {"class_type": "SamplerCustomAdvanced"},
            "10": {"class_type": "VAEDecode"},
            "92": {"class_type": "SaveVideo"},
        },
        **kwargs,
    }


def event(value=13, maximum=20, node="14", prompt_id="test-job"):
    return {
        "type": "progress",
        "data": {
            "prompt_id": prompt_id,
            "node": node,
            "value": value,
            "max": maximum,
        },
    }


def test_native_progress_and_stage_transition():
    tracker = ComfyProgress("http://localhost:8188", clock=lambda: 1700000000)
    tracker.set_connected(True)
    tracker.consume(event())
    result = tracker.snapshot(job())
    assert result["value"] == 13 and result["max"] == 20
    assert result["phase"] == "sampling" and result["connection"] == "connected"
    assert result["updated_at"] == "2023-11-14T22:13:20+00:00"
    tracker.consume({"type": "executing", "data": {"prompt_id": "test-job", "node": "10"}})
    assert tracker.snapshot(job())["phase"] == "decoding"
    assert tracker.snapshot(job())["value"] is None
    tracker.consume(event(20))  # 已结束节点的迟到事件不能覆盖新阶段。
    assert tracker.snapshot(job())["phase"] == "decoding"
    tracker.consume({"type": "executing", "data": {"prompt_id": "test-job", "node": None}})
    assert tracker.snapshot(job())["phase"] == "finalizing"


@pytest.mark.parametrize(
    "value,maximum",
    [(True, 20), (-1, 20), (21, 20), (1, 0), (1, True), ("1", 20), (float("nan"), 20)],
)
def test_invalid_counters_are_ignored(value, maximum):
    tracker = ComfyProgress("http://localhost:8188")
    tracker.consume(event(value, maximum))
    assert tracker.snapshot(job())["value"] is None


def test_unknown_jobs_nodes_terminal_and_legacy_jobs():
    tracker = ComfyProgress("http://localhost:8188")
    tracker.consume(event(prompt_id="other"))
    assert tracker.snapshot(job())["value"] is None
    tracker.consume(event(node="unknown"))
    assert tracker.snapshot(job())["value"] is None
    for options in (
        {"status": "completed"},
        {"status": "failed"},
        {"hidden": True},
        {"workflow": "lip_sync", "lip_sync_model": "soulx"},
    ):
        assert tracker.snapshot(job(**options)) is None


def test_reconnect_retains_last_observation_until_new_event():
    tracker = ComfyProgress("http://localhost:8188")
    tracker.set_connected(True)
    tracker.consume(event())
    tracker.set_connected(False)
    assert tracker.snapshot(job())["connection"] == "reconnecting"
    tracker.set_connected(True)
    assert tracker.snapshot(job())["connection"] == "syncing"
    tracker.consume(event(14))
    assert tracker.snapshot(job())["connection"] == "connected"
    assert tracker.snapshot(job())["value"] == 14
    tracker.consume(event(12))
    assert tracker.snapshot(job())["value"] == 14


def test_progress_state_and_bounded_cache():
    tracker = ComfyProgress("http://localhost:8188", max_jobs=2)
    tracker.consume(
        {
            "type": "progress_state",
            "data": {
                "prompt_id": "test-job",
                "nodes": {
                    "33": {"state": "finished", "value": 1, "max": 1},
                    "14": {"state": "running", "value": 3, "max": 20},
                },
            },
        }
    )
    assert tracker.snapshot(job())["value"] == 3
    for index in range(3):
        tracker.consume(event(prompt_id=str(index)))
    assert tracker.snapshot(job())["value"] is None


def test_node_start_placeholder_does_not_invent_a_step_count():
    tracker = ComfyProgress("http://localhost:8188")
    tracker.consume(
        {
            "type": "progress_state",
            "data": {
                "prompt_id": "test-job",
                "nodes": {
                    "10": {"state": "running", "value": 0, "max": 1},
                },
            },
        }
    )
    result = tracker.snapshot(job())
    assert result["phase"] == "decoding"
    assert result["value"] is None and result["max"] is None
    # 原生 progress 事件确实报告单步工作时，仍展示实际计数。
    tracker.consume(event(1, 1, node="10"))
    assert tracker.snapshot(job())["value"] == 1


def test_read_only_websocket_reconnect_and_cancel(monkeypatch):
    from websockets.asyncio.server import serve

    async def scenario():
        attempts = []
        observed = asyncio.Event()

        async def handler(ws):
            attempts.append(ws.request.path)
            await ws.send(b"preview")
            await ws.send("invalid json")
            await ws.send(json.dumps(event(len(attempts))))
            if len(attempts) == 1:
                await ws.close()
            else:
                observed.set()
                await ws.wait_closed()

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            tracker = ComfyProgress(f"http://127.0.0.1:{port}")
            task = asyncio.create_task(tracker.run(retry_delay=0.01))
            await asyncio.wait_for(observed.wait(), 3)
            for _ in range(100):
                if tracker.snapshot(job())["value"] == 2:
                    break
                await asyncio.sleep(0.01)
            assert tracker.snapshot(job())["value"] == 2
            assert attempts == ["/ws", "/ws"]
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            assert tracker.snapshot(job())["connection"] == "reconnecting"

    monkeypatch.setenv("HTTP_PROXY", "http://invalid.test:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://invalid.test:1")
    monkeypatch.setenv("ALL_PROXY", "http://invalid.test:1")
    asyncio.run(scenario())


def test_first_connection_failure_is_retryable_and_cancellable(monkeypatch):
    async def scenario():
        attempted = asyncio.Event()

        def fail(*args, **kwargs):
            assert kwargs["proxy"] is None
            attempted.set()
            raise OSError("offline")

        monkeypatch.setattr("minimax.comfy_progress.connect", fail)
        tracker = ComfyProgress("https://example.test/comfy")
        assert tracker.url == "wss://example.test/comfy/ws"
        task = asyncio.create_task(tracker.run(retry_delay=100))
        await asyncio.wait_for(attempted.wait(), 1)
        assert tracker.snapshot(job())["connection"] == "reconnecting"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)

    asyncio.run(scenario())
