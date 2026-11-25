from types import SimpleNamespace

import pytest

from minimax.gpu_backends import ComfyGpuBackend, WorkerGpuBackend


class Gateway:
    def __init__(self):
        self.queue = {"queue_running": [], "queue_pending": []}
        self.probe = {
            "cached_models": 1,
            "reserved_bytes": 100,
            "allocated_bytes": 0,
            "allocator_backend": "native",
            "release_pending": False,
            "free_bytes": 1000,
            "total_bytes": 2000,
        }
        self.freed = 0
        self.confirm = True

    def request(self, method, path, payload=None):
        if path == "/queue":
            return self.queue
        if path == "/minimax/gpu":
            return self.probe
        if path == "/free":
            self.freed += 1
            if self.confirm:
                self.probe.update(cached_models=0, reserved_bytes=0)
            return {}
        raise AssertionError(path)


def backend(gateway, **kwargs):
    return ComfyGpuBackend(gateway, active=lambda: False, **kwargs)


def test_comfy_empty_queue_is_not_empty_cache():
    gateway = Gateway()
    adapter = backend(gateway)
    assert adapter.snapshot()["state"] == "cached"
    adapter.release()
    assert adapter.snapshot()["state"] == "idle"
    assert gateway.freed == 1


def test_comfy_http_success_without_confirmation_times_out():
    gateway = Gateway()
    gateway.confirm = False
    ticks = iter([0, 0, 20])
    adapter = backend(gateway, clock=lambda: next(ticks), wait=lambda _: None)
    with pytest.raises(RuntimeError, match="确认"):
        adapter.release()


def test_comfy_active_or_malformed_queue_is_never_released():
    gateway = Gateway()
    for queue in ({}, {"queue_running": [[0, "external"]], "queue_pending": []}):
        gateway.queue = queue
        with pytest.raises(ValueError):
            backend(gateway).release()
    assert gateway.freed == 0


def test_pending_free_flag_is_not_release_confirmation():
    gateway = Gateway()
    gateway.probe.update(cached_models=0, reserved_bytes=0, release_pending=True)
    assert backend(gateway).snapshot()["state"] == "cached"


def test_probe_missing_or_malformed_fails_closed():
    gateway = Gateway()
    for probe in ({}, {"cached_models": False, "reserved_bytes": 0, "release_pending": False}):
        gateway.probe = probe
        with pytest.raises(ValueError):
            backend(gateway).snapshot()


def test_native_cache_requires_process_exit():
    process = SimpleNamespace(poll=lambda: None)
    controller = SimpleNamespace(busy=False, _runner=SimpleNamespace(_worker=process))
    adapter = WorkerGpuBackend(lambda: controller, owner="SoulX", release=lambda: None)
    assert adapter.snapshot()["state"] == "cached"
    with pytest.raises(RuntimeError, match="退出"):
        adapter.release()
    process.poll = lambda: 0
    adapter.release()
    assert adapter.snapshot()["state"] == "idle"


def test_native_running_not_killed():
    released = []
    controller = SimpleNamespace(busy=True, _runner=None)
    adapter = WorkerGpuBackend(
        lambda: controller, owner="SoulX", release=lambda: released.append(1)
    )
    with pytest.raises(ValueError):
        adapter.release()
    assert released == []


@pytest.mark.parametrize(
    "allocator,reserved,allocated,expected",
    [
        ("native", 32 * 1024**2, 0, "cached"),
        ("native", 0, 0, "idle"),
        ("cudaMallocAsync", 32 * 1024**2, 0, "idle"),
        ("cudaMallocAsync", 32 * 1024**2, 8519680, "idle"),
    ],
)
def test_allocator_pool_does_not_prove_models_are_cached(allocator, reserved, allocated, expected):
    gateway = Gateway()
    gateway.probe.update(
        cached_models=0,
        allocator_backend=allocator,
        reserved_bytes=reserved,
        allocated_bytes=allocated,
    )
    assert backend(gateway).snapshot()["state"] == expected


@pytest.mark.parametrize(
    "probe",
    [
        {"cached_models": 1},
        {"release_pending": True},
    ],
)
def test_async_allocator_still_requires_native_unload_evidence(probe):
    gateway = Gateway()
    gateway.probe.update(
        cached_models=0,
        reserved_bytes=33554432,
        allocated_bytes=8519680,
        allocator_backend="cudaMallocAsync",
    )
    gateway.probe.update(probe)
    assert backend(gateway).snapshot()["state"] == "cached"


def test_unknown_allocator_and_missing_allocation_field_fail_closed():
    gateway = Gateway()
    gateway.probe["allocator_backend"] = "future"
    with pytest.raises(ValueError):
        backend(gateway).snapshot()
    gateway.probe["allocator_backend"] = "cudaMallocAsync"
    del gateway.probe["allocated_bytes"]
    with pytest.raises(ValueError):
        backend(gateway).snapshot()
