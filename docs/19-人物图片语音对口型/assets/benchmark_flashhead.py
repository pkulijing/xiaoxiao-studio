"""调用官方入口，保留首轮和复用模型后的完整耗时；用目标应用的 Python 运行。"""

import argparse
import importlib.metadata
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--offload-between-runs", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    app, models, assets, output = (
        p.resolve() for p in (args.app, args.models, args.assets, args.output)
    )
    image = args.image.resolve() if args.image else assets / "input/portrait-realistic.png"
    output.mkdir(parents=True, exist_ok=False)
    os.chdir(app)
    sys.path.insert(0, str(app))

    import flash_head.src.modules.flash_head_model as model_module
    import generate_video as official
    import torch

    native_get_pipeline = official.get_pipeline
    native_run_pipeline = official.run_pipeline
    cached_pipeline = None
    load_seconds = None
    chunk_seconds = []

    def get_pipeline(**kwargs):
        nonlocal cached_pipeline, load_seconds
        if cached_pipeline is None:
            started = time.perf_counter()
            cached_pipeline = native_get_pipeline(**kwargs)
            torch.cuda.synchronize()
            load_seconds = time.perf_counter() - started
        elif args.offload_between_runs:
            for module in (
                cached_pipeline.model,
                cached_pipeline.vae.model,
                cached_pipeline.audio_encoder,
            ):
                module.to(cached_pipeline.device)
        return cached_pipeline

    def run_pipeline(*positional, **kwargs):
        torch.cuda.synchronize()
        started = time.perf_counter()
        result = native_run_pipeline(*positional, **kwargs)
        torch.cuda.synchronize()
        chunk_seconds.append(time.perf_counter() - started)
        return result

    official.get_pipeline = get_pipeline
    official.run_pipeline = run_pipeline
    report = {
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "gpu": torch.cuda.get_device_name(),
        "versions": {
            name: importlib.metadata.version(name)
            for name in ("torch", "diffusers", "transformers", "xfuser")
        },
        "flash_attention_2": model_module.FLASH_ATTN_2_AVAILABLE,
        "sage_attention": model_module.SAGE_ATTN_AVAILABLE,
        "native_settings": "Pro, 512x512, 25fps, 4 steps, bf16, compile enabled",
        "cases": [],
    }
    for name, audio in (
        ("ming-first", "speech-ming.wav"),
        ("ming-warm", "speech-ming.wav"),
        ("pause-warm", "speech-pause.wav"),
    ):
        chunk_seconds.clear()
        torch.cuda.reset_peak_memory_stats()
        started = time.perf_counter()
        official.generate(
            SimpleNamespace(
                ckpt_dir=str(models),
                wav2vec_dir=str(models / "wav2vec2-base-960h"),
                model_type="pro",
                cond_image=str(image),
                cond_image_dir=None,
                audio_path=str(assets / "input" / audio),
                save_file=str(output / f"{name}.mp4"),
                base_seed=42,
                use_face_crop=False,
                audio_encode_mode="stream",
            )
        )
        torch.cuda.synchronize()
        elapsed = time.perf_counter() - started
        media = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_format",
                    "-show_streams",
                    "-of",
                    "json",
                    str(output / f"{name}.mp4"),
                ],
                text=True,
            )
        )
        duration = float(media["format"]["duration"])
        case = {
            "name": name,
            "total_seconds": elapsed,
            "model_load_seconds": load_seconds if name == "ming-first" else 0,
            "video_chunk_seconds": list(chunk_seconds),
            "video_chunk_total_seconds": sum(chunk_seconds),
            "duration_seconds": duration,
            "total_seconds_per_output_second": elapsed / duration,
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
            "media": media,
        }
        report["cases"].append(case)
        if args.offload_between_runs:
            offload_started = time.perf_counter()
            for module in (
                cached_pipeline.model,
                cached_pipeline.vae.model,
                cached_pipeline.audio_encoder,
            ):
                module.to("cpu")
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            case["offload_seconds"] = time.perf_counter() - offload_started
            case["idle_allocated_bytes"] = torch.cuda.memory_allocated()
            case["idle_reserved_bytes"] = torch.cuda.memory_reserved()
        (output / "benchmark.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        )
        print(json.dumps({k: v for k, v in case.items() if k != "media"}), flush=True)


if __name__ == "__main__":
    main()
