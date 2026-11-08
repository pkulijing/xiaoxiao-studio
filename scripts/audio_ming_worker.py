#!/usr/bin/env python3
"""在独立进程中调用固定 Ming ComfyUI 原生适配，结果输出 PCM16 WAV。"""

import argparse
import importlib
import json
import random
import sys
import time
import types
import wave
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    output = Path(request["output"])
    if output.exists():
        raise FileExistsError(output)
    model_root = Path(request["model_root"]).resolve()
    main_root = model_root.parents[2]
    code = main_root / "third_party/ComfyUI-Ming-3-tts"
    sys.path.insert(0, str(main_root / "third_party/ComfyUI"))
    # 只导入推理模块，不加载其 Whisper/训练节点，也不从网络获取额外模型。
    package = types.ModuleType("minimax_ming_native")
    package.__path__ = [str(code)]
    sys.modules[package.__name__] = package
    sys.argv = [sys.argv[0]]
    import folder_paths
    import numpy as np
    import torch

    folder_paths.add_model_folder_path("ming_tts", str(model_root.parent))
    loader = importlib.import_module(package.__name__ + ".loader")
    runtime = importlib.import_module(package.__name__ + ".runtime")
    seed = int(request.get("seed", 42))
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    start = time.monotonic()
    model = loader.load_model(model_root.name, "bf16", "cuda:0", False)
    text, instruct = request["text"], request.get("instruct", "")
    reference = request.get("reference")
    refs = []
    if reference:
        with wave.open(reference, "rb") as handle:
            if handle.getsampwidth() != 2:
                raise ValueError("参考录音须为 PCM16 WAV")
            samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").copy()
            tensor = torch.from_numpy(samples).float().reshape(-1, handle.getnchannels()).T / 32768
            audio = {"waveform": tensor.unsqueeze(0), "sample_rate": handle.getframerate()}
        if not request.get("reference_text", "").strip():
            raise ValueError("声音克隆需要参考音频准确文字稿")
        if instruct.strip():
            task, values = "freeform", {"instruction": instruct}
        else:
            task, values = "clone", {"language": request.get("language", "Chinese")}
        refs = [{"audio": audio, "text": request["reference_text"]}]
    else:
        if not instruct.strip():
            raise ValueError("声音设计需要音色描述")
        task, values = "voice_design", {"style": instruct}
    # 社区节点平时由 ComfyUI 的 inference_mode 包裹；独立 worker 需保留此契约。
    with torch.inference_mode():
        result = runtime.synthesize(
            model,
            text,
            task,
            values,
            seed=seed,
            references=refs,
            cfg=2.0,
            flow_steps=10,
            max_steps=750,
            trim=True,
        )
    values = result["waveform"][0].detach().cpu().T.numpy()
    if not np.isfinite(values).all() or values.size == 0:
        raise ValueError("模型生成了无效音频")
    with output.open("xb") as file, wave.open(file, "wb") as handle:
        handle.setparams((values.shape[1], 2, result["sample_rate"], 0, "NONE", "not compressed"))
        handle.writeframes((values.clip(-1, 1) * 32767).astype("<i2").tobytes())
    torch.cuda.synchronize()
    metadata = {
        "model": "ming3",
        "sample_rate": result["sample_rate"],
        "seconds": values.shape[0] / result["sample_rate"],
        "elapsed": time.monotonic() - start,
        "peak_vram_mib": torch.cuda.max_memory_allocated() / 1024**2,
        "seed": seed,
        "task": task,
    }
    Path(request["metadata_output"]).write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    print(json.dumps(metadata))


if __name__ == "__main__":
    main()
