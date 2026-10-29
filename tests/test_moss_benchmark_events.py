import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "moss_benchmark_events", ROOT / "scripts/moss_benchmark_events.py"
)
sut = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sut)


def test_interval_fixture_and_cache():
    events = [
        {"monotonic_seconds": 1, "event": {"type": "execution_cached", "data": {"nodes": ["2"]}}},
        {"monotonic_seconds": 2, "event": {"type": "executing", "data": {"node": "1"}}},
        {"monotonic_seconds": 5, "event": {"type": "executing", "data": {"node": "7"}}},
        {"monotonic_seconds": 15, "event": {"type": "executing", "data": {"node": None}}},
    ]
    summary = sut.summarize_events(events)
    assert summary["cached_nodes"] == ["2"]
    assert summary["node_wall_seconds"] == {"1": 3, "7": 10}


def test_capture_happy_path_and_cleanup(tmp_path, monkeypatch):
    async def fake_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(sut.asyncio, "to_thread", fake_thread)

    class Ws:
        closed = False
        sent = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self.sent:
                self.sent = True
                return SimpleNamespace(
                    type=SimpleNamespace(name="TEXT"),
                    data='{"type":"executing","data":{"node":"1"}}',
                )
            await asyncio.sleep(100)

        async def close(self):
            self.closed = True

    ws = Ws()

    class Client:
        def json(self, method, path, payload=None):
            assert payload["client_id"] == "chosen"
            return {}

    class Runner:
        client = sut.EventClient(Client(), "chosen")

        def run(self, group, seed, run_id, **kwargs):
            self.client.json("POST", "/prompt", {"client_id": "wrong"})
            (tmp_path / run_id).mkdir()
            (tmp_path / run_id / "request.json").write_text('{"client_id":"wrong"}')
            return {"status": "success"}

    async def connect():
        return ws

    result = asyncio.run(sut.capture_run(Runner(), connect, tmp_path, "A", 42, "run"))
    assert result["status"] == "success"
    assert ws.closed
    assert "executing" in (tmp_path / "run/events.jsonl").read_text()
    assert json.loads((tmp_path / "run/request.json").read_text())["client_id"] == "chosen"
    assert (tmp_path / "run/events_summary.json").exists()


def test_capture_error_cleanup(tmp_path, monkeypatch):
    async def fake_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(sut.asyncio, "to_thread", fake_thread)

    class Ws:
        closed = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(100)

        async def close(self):
            self.closed = True

    ws = Ws()

    class Runner:
        def run(self, *args, **kwargs):
            raise RuntimeError("fixture failure")

    async def connect():
        return ws

    with pytest.raises(RuntimeError, match="fixture failure"):
        asyncio.run(sut.capture_run(Runner(), connect, tmp_path, "A", 42, "failed"))
    assert ws.closed
    assert (tmp_path / "failed.events.pending.jsonl").exists()


def test_cancellation_stops_local_worker_and_keeps_artifacts(tmp_path, monkeypatch):
    async def scenario():
        started = asyncio.Event()
        worker_exited = asyncio.Event()
        tokens = []

        class Ws:
            closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                await asyncio.sleep(100)

            async def close(self):
                self.closed = True

        ws = Ws()

        class Runner:
            client = SimpleNamespace(client_id="actual-client")

            def run(self):
                pass

        async def fake_thread(function, *args, **kwargs):
            token = kwargs.get("cancel_event")
            tokens.append(token)
            directory = tmp_path / "cancelled"
            directory.mkdir()
            (directory / "request.json").write_text('{"client_id":"wrong"}')
            started.set()
            try:
                while token is None or not token.is_set():
                    await asyncio.sleep(0)
            finally:
                worker_exited.set()
            return {"status": "cancelled"}

        monkeypatch.setattr(sut.asyncio, "to_thread", fake_thread)

        async def connect():
            return ws

        task = asyncio.create_task(
            sut.capture_run(Runner(), connect, tmp_path, "A", 42, "cancelled")
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert worker_exited.is_set(), "capture 已结束但本地 HTTP worker 仍在运行"
        assert tokens[0].is_set()
        assert ws.closed
        assert (tmp_path / "cancelled/events.jsonl").exists()
        assert (
            json.loads((tmp_path / "cancelled/request.json").read_text())["client_id"]
            == "actual-client"
        )

    asyncio.run(scenario())
