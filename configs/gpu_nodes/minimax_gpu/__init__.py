"""只读显存释放证据；卸载仍由 ComfyUI 原生 /free 和执行线程完成。"""

import comfy.model_management as memory
import torch
from aiohttp import web
from server import PromptServer

NODE_CLASS_MAPPINGS = {}


@PromptServer.instance.routes.get("/minimax/gpu")
async def gpu_status(_request):
    queue = PromptServer.instance.prompt_queue
    flags = queue.get_flags(reset=False)
    device = memory.get_torch_device()
    is_cuda = device.type == "cuda"
    free = memory.get_free_memory(device)
    return web.json_response(
        {
            "cached_models": len(memory.current_loaded_models),
            "reserved_bytes": torch.cuda.memory_reserved(device) if is_cuda else 0,
            "free_bytes": int(free),
            "total_bytes": int(memory.get_total_memory(device)),
            "release_pending": bool(flags.get("unload_models") or flags.get("free_memory")),
        }
    )
