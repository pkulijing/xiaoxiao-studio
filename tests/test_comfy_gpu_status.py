import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace


def test_status_extension_reports_native_release_evidence_without_resetting_flags(monkeypatch):
    registered, flag_reads = [], []
    flags = {"unload_models": True}

    def get_flags(*, reset=True):
        flag_reads.append(reset)
        return flags.copy()

    routes = SimpleNamespace(get=lambda path: lambda function: registered.append(path) or function)
    server = ModuleType("server")
    server.PromptServer = SimpleNamespace(
        instance=SimpleNamespace(routes=routes, prompt_queue=SimpleNamespace(get_flags=get_flags))
    )
    memory = ModuleType("comfy.model_management")
    memory.__file__ = "/tmp/comfy-fixture/comfy/model_management.py"
    memory.soft_empty_cache = lambda: None
    memory.get_torch_device = lambda: SimpleNamespace(type="cuda")
    memory.get_free_memory = lambda _: 4 * 1024**3
    memory.get_total_memory = lambda _: 24 * 1024**3
    memory.current_loaded_models = [object(), object()]
    comfy = ModuleType("comfy")
    comfy.model_management = memory
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(
        memory_reserved=lambda _: 1024**3,
        memory_allocated=lambda _: 512,
        get_allocator_backend=lambda: "cudaMallocAsync",
    )
    aiohttp = ModuleType("aiohttp")
    aiohttp.web = SimpleNamespace(json_response=lambda body: body)
    for name, value in {
        "server": server,
        "comfy": comfy,
        "comfy.model_management": memory,
        "torch": torch,
        "aiohttp": aiohttp,
    }.items():
        monkeypatch.setitem(sys.modules, name, value)
    path = Path(__file__).resolve().parents[1] / "configs/gpu_nodes/minimax_gpu/__init__.py"
    spec = importlib.util.spec_from_file_location("fixture_gpu_extension", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    body = asyncio.run(module.gpu_status(None))
    assert registered == ["/minimax/gpu"]
    assert body == {
        "cached_models": 2,
        "reserved_bytes": 1024**3,
        "allocated_bytes": 512,
        "allocator_backend": "cudaMallocAsync",
        "free_bytes": 4 * 1024**3,
        "total_bytes": 24 * 1024**3,
        "release_pending": True,
    }
    assert flags == {"unload_models": True} and flag_reads == [False]
    memory.current_loaded_models.clear()
    torch.cuda.memory_reserved = lambda _: 0
    flags.clear()
    body = asyncio.run(module.gpu_status(None))
    assert body["cached_models"] == body["reserved_bytes"] == 0
    assert body["release_pending"] is False

    # flags 已被原生执行线程取走，卸载仍在执行，不能提前确认。
    flags["free_memory"] = True
    module.observed_flags()
    flags.clear()
    assert asyncio.run(module.gpu_status(None))["release_pending"] is True
    module.observed_empty_cache()  # 模型卸载函数内的清理不是最终完成。
    assert asyncio.run(module.gpu_status(None))["release_pending"] is True
    namespace = {"empty_cache": module.observed_empty_cache}
    exec(
        compile("def prompt_worker(): empty_cache()", "/tmp/comfy-fixture/main.py", "exec"),
        namespace,
    )
    namespace["prompt_worker"]()
    assert asyncio.run(module.gpu_status(None))["release_pending"] is False
