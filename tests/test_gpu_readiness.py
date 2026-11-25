import pytest

from minimax.gpu_readiness import MIN_FREE_BYTES, ensure_gpu_memory


@pytest.mark.parametrize("free", [MIN_FREE_BYTES, 20 * 1024**3])
def test_enough_memory(free):
    ensure_gpu_memory(lambda: free)


def test_insufficient_memory_reports_without_other_backend_side_effects():
    with pytest.raises(RuntimeError, match="显存不足"):
        ensure_gpu_memory(lambda: 0)


def test_geometry_specific_budget():
    with pytest.raises(RuntimeError, match="21 GiB"):
        ensure_gpu_memory(lambda: 18 * 1024**3, required_bytes=21 * 1024**3)
    ensure_gpu_memory(lambda: 22 * 1024**3, required_bytes=21 * 1024**3)
