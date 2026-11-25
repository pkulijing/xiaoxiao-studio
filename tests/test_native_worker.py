import json
import os
import sys

import pytest

from minimax.native_worker import NativeWorker


@pytest.fixture
def worker(tmp_path):
    def create(code, timeout=2):
        script = tmp_path / "worker.py"
        script.write_text(code)
        return NativeWorker(
            [sys.executable, "-u", str(script)],
            cwd=tmp_path,
            log=tmp_path / "worker.log",
            timeout=timeout,
            env={"PATH": os.defpath},
        )

    return create


def test_protocol_streams_events_then_done_and_reuses_process(worker):
    code = "import sys,json,os\nfor line in sys.stdin:\n print(json.dumps({'event':'chunk','pid':os.getpid()}),flush=True)\n print(json.dumps({'event':'done'}),flush=True)\n"
    with worker(code) as native:
        first = list(native.events({"action": "push"}))
        second = list(native.events({"action": "finish"}))
        assert [r["event"] for r in first] == ["chunk", "done"]
        assert first[0]["pid"] == second[0]["pid"]
        pid = first[0]["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.parametrize(
    "reply", ["not-json", json.dumps({"event": "error", "message": "bad media"}), "[]"]
)
def test_invalid_protocol_is_an_error(worker, reply):
    with (
        worker(f"import sys\nsys.stdin.readline()\nprint({reply!r},flush=True)\n") as native,
        pytest.raises(RuntimeError),
    ):
        list(native.events({}))


def test_timeout_and_cancellation_stop_worker(worker):
    with worker("import time\ntime.sleep(60)", timeout=0.1) as native, pytest.raises(TimeoutError):
        list(native.events({}))
    with worker("import time\ntime.sleep(60)") as native:

        def check():
            raise InterruptedError("stop")

        with pytest.raises(InterruptedError):
            list(native.events({}, check=check))


def test_closed_worker_cannot_restart(worker):
    native = worker("import sys\n")
    native.close()
    with pytest.raises(RuntimeError):
        list(native.events({}))


def test_failed_close_can_retry_unreaped_process(worker, monkeypatch):
    import io
    import subprocess
    from types import SimpleNamespace

    calls = []
    process = SimpleNamespace(pid=1234567, returncode=None, stdin=io.BytesIO(), stdout=io.BytesIO())

    def wait(timeout):
        calls.append(timeout)
        if len(calls) <= 2:
            raise subprocess.TimeoutExpired("fixture", timeout)
        process.returncode = 0
        return 0

    process.wait, process.poll = wait, lambda: process.returncode
    monkeypatch.setattr("minimax.native_worker.os.killpg", lambda *_: None)
    native = worker("")
    native.process = process
    with pytest.raises(subprocess.TimeoutExpired):
        native.close()
    native.close()
    assert process.poll() == 0
    assert process.stdout.closed
