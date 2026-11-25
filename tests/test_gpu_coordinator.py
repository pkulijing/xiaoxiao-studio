import threading

import pytest

from minimax.gpu_coordinator import GpuCoordinator


class Backend:
    def __init__(self, state="idle"):
        self.state = state
        self.releases = 0
        self.fail = False

    def snapshot(self):
        return {"state": self.state}

    def release(self):
        self.releases += 1
        if self.fail:
            raise RuntimeError("unload failed")
        self.state = "idle"


@pytest.fixture
def coordinator():
    backends = {name: Backend() for name in ("comfy", "soulx")}
    ticks = [0]
    gpu = GpuCoordinator(backends, clock=lambda: ticks[0])
    return gpu, backends, ticks


def test_cross_runtime_releases_cache_but_same_runtime_reuses(coordinator):
    gpu, backends, _ = coordinator
    backends["soulx"].state = "cached"
    with gpu.operation("submit"):
        gpu.prepare({"soulx"})
    assert backends["soulx"].releases == 0
    with gpu.operation("submit"):
        gpu.prepare({"comfy"})
    assert backends["soulx"].releases == 1


def test_running_or_unknown_backend_blocks_without_release(coordinator):
    gpu, backends, _ = coordinator
    for state in ("running", "unknown", "release_failed"):
        backends["soulx"].state = state
        with pytest.raises(ValueError), gpu.operation("submit"):
            gpu.prepare({"comfy"})
    assert backends["soulx"].releases == 0


def test_failed_release_blocks_until_explicit_retry(coordinator):
    gpu, backends, _ = coordinator
    backend = backends["soulx"]
    backend.state, backend.fail = "cached", True
    with pytest.raises(RuntimeError, match="unload failed"):
        gpu.release()
    assert gpu.snapshot()["state"] == "release_failed"
    backend.fail = False
    with pytest.raises(ValueError, match="释放"), gpu.operation("submit"):
        gpu.prepare({"comfy"})
    gpu.release()
    assert gpu.snapshot()["state"] == "idle"


def test_repeated_release_is_idempotent(coordinator):
    gpu, backends, _ = coordinator
    backends["soulx"].state = "cached"
    gpu.release()
    gpu.release()
    assert backends["soulx"].releases == 1


def test_submission_and_release_are_mutually_exclusive(coordinator):
    gpu, _, _ = coordinator
    entered, leave = threading.Event(), threading.Event()

    def submit():
        with gpu.operation("submit"):
            entered.set()
            assert leave.wait(3)

    thread = threading.Thread(target=submit)
    thread.start()
    try:
        assert entered.wait(3)
        assert gpu.snapshot()["state"] == "reserving"
        with pytest.raises(ValueError, match="协调"):
            gpu.release()
        with pytest.raises(ValueError, match="协调"), gpu.operation("submit"):
            pass
    finally:
        leave.set()
        thread.join(3)
    assert not thread.is_alive()
    assert gpu.snapshot()["state"] == "idle"


def test_idle_timeout_counts_from_last_running_observation(coordinator):
    gpu, backends, ticks = coordinator
    backends["soulx"].state = "running"
    gpu.tick()
    ticks[0] = 100
    backends["soulx"].state = "cached"
    gpu.tick()
    ticks[0] = 399
    gpu.tick()
    assert backends["soulx"].releases == 0
    ticks[0] = 400
    gpu.tick()
    assert backends["soulx"].releases == 1


def test_busy_is_never_force_released(coordinator):
    gpu, backends, _ = coordinator
    backends["comfy"].state = "running"
    backends["soulx"].state = "cached"
    with pytest.raises(ValueError):
        gpu.release()
    assert all(backend.releases == 0 for backend in backends.values())


def test_nested_start_uses_same_reservation(coordinator):
    gpu, _, _ = coordinator
    with gpu.operation("submit"):
        generation = gpu.snapshot()["generation"]
        with gpu.operation("submit"):
            assert gpu.snapshot()["generation"] == generation
        assert gpu.snapshot()["state"] == "reserving"
    assert gpu.snapshot()["state"] == "idle"


@pytest.mark.parametrize("runtime", ["comfy", "soulx"])
def test_short_same_runtime_use_resets_old_idle_deadline(coordinator, runtime):
    gpu, backends, ticks = coordinator
    backends[runtime].state = "cached"
    gpu.tick()
    ticks[0] = 290
    with gpu.operation("submit"):
        gpu.prepare({runtime})
        backends[runtime].state = "running"
    ticks[0] = 295
    backends[runtime].state = "cached"
    gpu.tick()
    ticks[0] = 300
    gpu.tick()
    assert backends[runtime].releases == 0
    ticks[0] = 595
    gpu.tick()
    assert backends[runtime].releases == 1
