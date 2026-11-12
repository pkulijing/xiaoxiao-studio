import pytest

from minimax.gpu_readiness import ensure_gpu_ready


@pytest.mark.parametrize("free", [12 * 1024**3, 20 * 1024**3])
def test_enough_memory_does_not_contact_comfy(free):
    def unexpected(*args):
        raise AssertionError("unexpected Comfy request")

    ensure_gpu_ready(lambda: free, unexpected, unexpected)


@pytest.mark.parametrize(
    "queue",
    [
        {"queue_running": [1], "queue_pending": []},
        {"queue_running": [], "queue_pending": [1]},
        {},
        {"queue_running": None, "queue_pending": []},
    ],
)
def test_busy_or_unknown_queue_never_unloads(queue):
    unloaded = []
    with pytest.raises(RuntimeError):
        ensure_gpu_ready(lambda: 0, lambda: queue, lambda: unloaded.append(True))
    assert unloaded == []


def test_idle_cache_is_unloaded_and_memory_rechecked():
    readings = iter([0, 14 * 1024**3])
    unloaded = []
    ensure_gpu_ready(
        lambda: next(readings),
        lambda: {"queue_running": [], "queue_pending": []},
        lambda: unloaded.append(True),
    )
    assert unloaded == [True]


def test_native_unload_does_not_free_enough_memory():
    ticks = iter([0, 0, 16])
    with pytest.raises(RuntimeError, match="显存"):
        ensure_gpu_ready(
            lambda: 0,
            lambda: {"queue_running": [], "queue_pending": []},
            lambda: None,
            clock=lambda: next(ticks),
            wait=lambda _: None,
        )


def test_queue_becomes_busy_during_wait():
    queues = iter(
        [{"queue_running": [], "queue_pending": []}, {"queue_running": [1], "queue_pending": []}]
    )
    with pytest.raises(RuntimeError, match="ComfyUI"):
        ensure_gpu_ready(lambda: 0, lambda: next(queues), lambda: None)


def test_unavailable_comfy_is_reported_without_unload():
    def unavailable():
        raise OSError("offline")

    with pytest.raises(RuntimeError, match="ComfyUI"):
        ensure_gpu_ready(lambda: 0, unavailable, lambda: pytest.fail("unloaded"))


def test_rectangular_generation_uses_its_larger_memory_budget():
    readings = iter([18 * 1024**3, 22 * 1024**3])
    unloaded = []
    ensure_gpu_ready(
        lambda: next(readings),
        lambda: {"queue_running": [], "queue_pending": []},
        lambda: unloaded.append(True),
        required_bytes=21 * 1024**3,
    )
    assert unloaded == [True]
