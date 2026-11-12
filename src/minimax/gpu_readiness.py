"""显存不足时，仅请求空闲 ComfyUI 卸载模型缓存。"""

import json
import time
import urllib.request

MIN_FREE_BYTES = 12 * 1024**3


def comfy_request(route, payload=None):
    # 固定本机接口，不把 localhost 请求送入宿主代理。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        "http://127.0.0.1:8188" + route,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(request, timeout=2) as response:
        body = response.read(65537)
    if len(body) > 65536:
        raise ValueError("ComfyUI 响应过大")
    return json.loads(body) if body else None


def ensure_gpu_ready(
    free_bytes,
    queue_snapshot,
    unload,
    *,
    required_bytes=MIN_FREE_BYTES,
    clock=time.monotonic,
    wait=time.sleep,
):
    if free_bytes() >= required_bytes:
        return

    def check_idle():
        try:
            queue = queue_snapshot()
        except (OSError, ValueError) as error:
            raise RuntimeError("显存不足，无法确认 ComfyUI 是否空闲；请释放显存后重试") from error
        if not isinstance(queue, dict) or any(
            not isinstance(queue.get(key), list) for key in ("queue_running", "queue_pending")
        ):
            raise RuntimeError("ComfyUI 队列状态无效，未释放模型缓存")
        if queue["queue_running"] or queue["queue_pending"]:
            raise RuntimeError("显存不足且 ComfyUI 有任务，请等任务完成后重试")

    check_idle()
    try:
        unload()
    except (OSError, ValueError) as error:
        raise RuntimeError("ComfyUI 模型缓存释放请求失败，请释放显存后重试") from error
    deadline = clock() + 15
    while True:
        check_idle()
        if free_bytes() >= required_bytes:
            return
        if clock() >= deadline:
            raise RuntimeError(
                f"释放 ComfyUI 缓存后显存仍不足，需要至少 {required_bytes / 1024**3:g} GiB 空闲显存"
            )
        wait(0.2)
