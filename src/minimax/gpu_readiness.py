"""模型worker的实际显存预算检查；跨运行时释放仅由主站协调器负责。"""

MIN_FREE_BYTES = 12 * 1024**3


def ensure_gpu_memory(free_bytes, *, required_bytes=MIN_FREE_BYTES):
    """worker 只检查自己的预算，不能越过主站协调器卸载其他运行时。"""
    available = free_bytes()
    if available < required_bytes:
        raise RuntimeError(
            f"空闲显存不足，需要至少 {required_bytes / 1024**3:g} GiB；"
            "请从网站GPU状态释放空闲资源后重试"
        )
