import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace


def test_status_extension_reports_native_release_evidence_without_resetting_flags(monkeypatch):
    registered, flag_reads = [], []
    flags = {"unload_models": True}

    def get_flags(*, reset):
        flag_reads.append(reset)
        return flags.copy()

    routes = SimpleNamespace(get=lambda path: lambda function: registered.append(path) or function)
    server = ModuleType("server")
    server.PromptServer = SimpleNamespace(
        instance=SimpleNamespace(routes=routes, prompt_queue=SimpleNamespace(get_flags=get_flags))
    )
    memory = ModuleType("comfy.model_management")
    memory.get_torch_device = lambda: SimpleNamespace(type="cuda")
    memory.get_free_memory = lambda _: 4 * 1024**3
    memory.get_total_memory = lambda _: 24 * 1024**3
    memory.current_loaded_models = [object(), object()]
    comfy = ModuleType("comfy")
    comfy.model_management = memory
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(memory_reserved=lambda _: 1024**3)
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
