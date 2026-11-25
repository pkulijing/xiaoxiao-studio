"""只读显存释放证据；卸载仍由 ComfyUI 原生 /free 和执行线程完成。"""

import sys
from functools import wraps
from pathlib import Path
from threading import RLock

import comfy.model_management as memory
import torch
from aiohttp import web
from server import PromptServer

NODE_CLASS_MAPPINGS = {}

# 原生执行线程会先清队列 flags，再卸载模型、清执行缓存和同步 CUDA。
# 只观察这段生命周期，不能把 flags 消失误当成执行已结束。
_lock = RLock()
_releasing = False
_queue = PromptServer.instance.prompt_queue
_native_get_flags = _queue.get_flags
_native_empty_cache = memory.soft_empty_cache
_worker_file = str(Path(memory.__file__).resolve().parent.parent / "main.py")


@wraps(_native_get_flags)
def observed_flags(reset=True):
    global _releasing
    with _lock:
        flags = _native_get_flags(reset=reset)
        if reset and (flags.get("unload_models") or flags.get("free_memory")):
            _releasing = True
        return flags


@wraps(_native_empty_cache)
def observed_empty_cache(*args, **kwargs):
    global _releasing
    result = _native_empty_cache(*args, **kwargs)
    caller = sys._getframe(1).f_code
    # unload_all_models 内部也会调用；必须等 prompt_worker 的最终清理调用返回。
    if caller.co_name == "prompt_worker" and caller.co_filename == _worker_file:
        with _lock:
            _releasing = False
    return result


_queue.get_flags = observed_flags
memory.soft_empty_cache = observed_empty_cache


@PromptServer.instance.routes.get("/minimax/gpu")
async def gpu_status(_request):
    queue = PromptServer.instance.prompt_queue
    with _lock:
        flags = queue.get_flags(reset=False)
        releasing = _releasing
    device = memory.get_torch_device()
    is_cuda = device.type == "cuda"
    free = memory.get_free_memory(device)
    return web.json_response(
        {
            "cached_models": len(memory.current_loaded_models),
            "reserved_bytes": torch.cuda.memory_reserved(device) if is_cuda else 0,
            "allocated_bytes": torch.cuda.memory_allocated(device) if is_cuda else 0,
            "allocator_backend": torch.cuda.get_allocator_backend() if is_cuda else "cpu",
            "free_bytes": int(free),
            "total_bytes": int(memory.get_total_memory(device)),
            "release_pending": bool(
                releasing or flags.get("unload_models") or flags.get("free_memory")
            ),
        }
    )
