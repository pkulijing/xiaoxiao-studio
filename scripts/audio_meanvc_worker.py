#!/usr/bin/env python3
"""Run a single MeanVC2 file conversion in its isolated Python environment."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SOURCE_REVISION = "13acf84c1bf135ea5edad9c245b345289b06b33e"
MODEL_REVISION = "39cdd19522fe896c227da691314d9a0e3b995486"


def absolute_path(value: object, field: str) -> Path:
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError(f"{field} must be an absolute path")
    return Path(value).resolve()


def validate_request(request: dict) -> dict:
    """Check paths and supported options before loading any model or GPU state."""
    if request.get("conversion_mode", "preserve") != "preserve":
        raise ValueError("conversion_mode must be preserve; MeanVC2 has no style mode")
    result = dict(request)
    for name in ("source", "reference", "model_root", "output", "metadata_output"):
        result[name] = absolute_path(request.get(name), name)
    result["repo_root"] = absolute_path(
        request["repo_root"]
        if "repo_root" in request
        else str(result["model_root"].parents[2] / "third_party/MeanVC2"),
        "repo_root",
    )
    for name in ("source", "reference"):
        if not result[name].is_file():
            raise FileNotFoundError(f"{name}: {result[name]}")
    for name in ("output", "metadata_output"):
        if result[name].exists():
            raise FileExistsError(f"{name} already exists: {result[name]}")
    if result["output"] == result["metadata_output"]:
        raise ValueError("output and metadata_output must differ")
    seed = request.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32:
        raise ValueError("seed must be an integer in [0, 2**32)")
    steps = request.get("steps", 3)
    if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= 10:
        raise ValueError("steps must be an integer from 1 to 10")
    device = request.get("device", "cuda")
    if device not in {"cpu", "cuda"}:
        raise ValueError("device must be cpu or cuda")
    threads = request.get("cpu_threads", 4)
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 32:
        raise ValueError("cpu_threads must be an integer from 1 to 32")
    result.update(seed=seed, steps=steps, device=device, cpu_threads=threads)
    return result


def validate_audio(path: Path, *, max_duration: float = 90):
    import numpy as np
    import soundfile as sf

    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    duration = len(audio) / rate
    if not 0.5 <= duration <= max_duration:
        raise ValueError(f"{path.name}: audio duration must be 0.5–{max_duration:g} seconds")
    if not np.isfinite(audio).all() or float(np.max(np.abs(audio))) < 1e-5:
        raise ValueError(f"{path.name}: audio is silent or contains non-finite samples")
    return audio.mean(axis=1), rate


def convert_windows(source, render):
    """Bound native GPU tensors and preserve the source time axis.

    Native ASR strides 160 ms and drops its incomplete final window. Window
    origins share that grid. Only input context outside the recording is zero
    padded; missing converted output is an error, never padded into success.
    """
    import numpy as np

    rate, core, context, overlap, grid = 16000, 320000, 15360, 640, 2560
    source = np.asarray(source, dtype=np.float32)
    if source.ndim != 1 or not len(source) or not np.isfinite(source).all():
        raise ValueError("source must contain finite mono samples")
    result = np.zeros(len(source), dtype=np.float32)
    weights = np.zeros(len(source), dtype=np.float32)
    count = skipped = max_window = 0
    generated_lengths = []
    for start in range(0, len(source), core):
        end = min(start + core, len(source))
        keep_start, keep_end = max(0, start - overlap), min(len(source), end + overlap)
        input_start = ((keep_start - context) // grid) * grid
        input_end = keep_end + context
        window = np.zeros(input_end - input_start, dtype=np.float32)
        real_start, real_end = max(0, input_start), min(len(source), input_end)
        window[real_start - input_start : real_end - input_start] = source[real_start:real_end]
        max_window = max(max_window, len(window))
        count += 1
        if float(np.max(np.abs(window))) < 1e-5:
            converted = window
            skipped += 1
        else:
            converted = np.asarray(render(window), dtype=np.float32)
        left, right = keep_start - input_start, keep_end - input_start
        if converted.ndim != 1 or len(converted) < right or not np.isfinite(converted).all():
            raise RuntimeError("MeanVC2 window output does not cover its source interval")
        generated_lengths.append(len(converted))
        retained = converted[left:right]
        weight = np.ones(len(retained), dtype=np.float32)
        if start:
            fade = min(2 * overlap, len(weight))
            weight[:fade] = np.linspace(0, 1, fade, dtype=np.float32)
        if end < len(source):
            fade = min(2 * overlap, len(weight))
            weight[-fade:] = np.minimum(weight[-fade:], np.linspace(1, 0, fade, dtype=np.float32))
        result[keep_start:keep_end] += retained * weight
        weights[keep_start:keep_end] += weight
    if not (weights > 0).all():
        raise RuntimeError("MeanVC2 windows failed to cover every source sample")
    result /= weights
    return result, {
        "window_count": count,
        "silent_window_count": skipped,
        "core_seconds": core / rate,
        "context_seconds": context / rate,
        "crossfade_seconds": 2 * overlap / rate,
        "input_origin_grid_seconds": grid / rate,
        "boundary_context": "zero input padding outside source only",
        "covered_source_samples": len(source),
        "maximum_input_window_samples": max_window,
        "generated_window_samples": generated_lengths,
        "global_input_padding_samples": {"before": context, "after": context},
    }


def prepare_waveform(samples):
    import numpy as np

    if samples.ndim != 1 or len(samples) == 0 or not np.isfinite(samples).all():
        raise RuntimeError("MeanVC2 produced empty or invalid output")
    peak = float(np.max(np.abs(samples)))
    if peak < 1e-5:
        raise RuntimeError("MeanVC2 produced silent output")
    gain = min(1.0, 0.98 / peak)
    return samples * gain, peak, gain


def publish_exclusive(temporary: Path, destination: Path) -> None:
    # Hard linking a completed local file fails rather than overwriting a racing job.
    os.link(temporary, destination)


def publish_metadata(metadata: dict, destination: Path) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, delete=False, suffix=".json"
        ) as stream:
            temporary = Path(stream.name)
            json.dump(metadata, stream, ensure_ascii=False, indent=2)
        publish_exclusive(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(request: dict) -> dict:
    request = validate_request(request)
    started = time.perf_counter()
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/meanvc-matplotlib")

    import numpy as np
    import soundfile as sf
    import torch
    from safetensors.torch import load_file

    model_root = request["model_root"]
    required = (
        "fastu2pp_160ms.pt",
        "meanvc2_120ms_40ms.safetensors",
        "vocos.pt",
        "wavlm_large_cfg.pt",
        "wavlm_large_finetune.pth",
    )
    for filename in required:
        if not (model_root / filename).is_file():
            raise FileNotFoundError(f"Missing MeanVC2 model component: {model_root / filename}")
    revision = subprocess.run(
        ["git", "-C", str(request["repo_root"]), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if revision != SOURCE_REVISION:
        raise ValueError(f"MeanVC2 source revision differs from pinned version: {revision}")
    source, source_rate = validate_audio(request["source"], max_duration=600)
    reference, reference_rate = validate_audio(request["reference"], max_duration=90)
    device = request["device"]
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but not available; no silent CPU fallback")
    torch.set_num_threads(request["cpu_threads"])
    random.seed(request["seed"])
    np.random.seed(request["seed"])
    torch.manual_seed(request["seed"])
    if device == "cuda":
        torch.cuda.manual_seed_all(request["seed"])
        torch.cuda.reset_peak_memory_stats()
    sys.path.insert(0, str(request["repo_root"]))
    sys.path.insert(0, str(request["repo_root"] / "src/infer"))
    from infer_e2e import (
        MODEL_PRESETS,
        DiT,
        extract_bn,
        extract_spk_emb,
        load_asr_model,
        vc_inference,
    )
    from runtime.src.speaker import ECAPA_TDNN_SMALL

    # Use the upstream runtime's configuration-based constructor so base WavLM
    # weights need not be loaded twice. Fine-tuned weights contain the backbone.
    speaker = ECAPA_TDNN_SMALL(
        feat_dim=1024, feat_type="wavlm_large", config_path=str(model_root / "wavlm_large_cfg.pt")
    )
    checkpoint = torch.load(
        model_root / "wavlm_large_finetune.pth", map_location="cpu", weights_only=True
    )
    speaker_state = dict(checkpoint.get("model", checkpoint))
    # The public training checkpoint includes a speaker-classification head,
    # which is absent from the inference-only upstream encoder.
    speaker_state.pop("loss_calculator.projection.weight", None)
    speaker.load_state_dict(speaker_state, strict=True)
    speaker.to(device).eval()
    asr = load_asr_model(str(model_root / "fastu2pp_160ms.pt"), "cpu")
    configuration = json.loads(
        (request["repo_root"] / "src/config/config_120ms_40ms.json").read_text(encoding="utf-8")
    )
    converter = DiT(**configuration["model"])
    state = load_file(str(model_root / "meanvc2_120ms_40ms.safetensors"))
    state = {
        k.removeprefix("ema_model."): v for k, v in state.items() if k not in {"initted", "step"}
    }
    converter.load_state_dict(state, strict=True)
    converter.to(device).float().eval()
    vocoder = torch.jit.load(str(model_root / "vocos.pt"), map_location=device).eval()
    preset = MODEL_PRESETS["120ms"]
    output = request["output"]
    metadata_output = request["metadata_output"]
    output.parent.mkdir(parents=True, exist_ok=True)
    metadata_output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="meanvc-", dir=output.parent) as directory:
        temporary = Path(directory)
        # Native feature extraction reads PCM16. Normalize its inputs explicitly.
        source_wav, reference_wav = temporary / "source.wav", temporary / "reference.wav"
        sf.write(source_wav, source, source_rate, subtype="PCM_16")
        sf.write(reference_wav, reference, reference_rate, subtype="PCM_16")
        if source_rate != 16000:
            import librosa

            source = librosa.resample(
                source, orig_sr=source_rate, target_sr=16000, res_type="soxr_hq"
            )
        embedding = extract_spk_emb(str(reference_wav), speaker, device)

        def render(window):
            sf.write(source_wav, window, 16000, subtype="PCM_16")
            with torch.inference_mode():
                bn = extract_bn(
                    str(source_wav),
                    asr,
                    window=preset["bn_window"],
                    stride=preset["bn_stride"],
                    offset_init=preset["offset_init"],
                    offset_step=preset["offset_step"],
                    req_cache=preset["req_cache"],
                )
                _, waveform = vc_inference(
                    converter,
                    vocoder,
                    bn,
                    embedding,
                    preset["chunk_size"],
                    preset["block_size"],
                    request["steps"],
                    device,
                )
            return waveform.detach().cpu().reshape(-1).numpy()

        result, window_metadata = convert_windows(source, render)
        result, raw_output_peak, output_gain = prepare_waveform(result)
        temporary_wav = temporary / "converted.wav"
        sf.write(temporary_wav, result, 16000, subtype="PCM_16")
        decoded, rate = sf.read(temporary_wav)
        if rate != 16000 or len(decoded) != len(result):
            raise RuntimeError("Generated WAV failed decode validation")
        metadata = {
            "model": "MeanVC2",
            "model_variant": "120ms_40ms",
            "conversion_mode": "preserve",
            "source_revision": SOURCE_REVISION,
            "model_revision": MODEL_REVISION,
            "cpu_threads": request["cpu_threads"],
            "model_root": str(model_root),
            "repo_root": str(request["repo_root"]),
            "seed": request["seed"],
            "steps": request["steps"],
            "device": device,
            "sample_rate": rate,
            "duration_seconds": len(result) / rate,
            "raw_output_peak": raw_output_peak,
            "output_gain": output_gain,
            "elapsed_seconds": time.perf_counter() - started,
            "source_sha256": hashlib.sha256(request["source"].read_bytes()).hexdigest(),
            "reference_sha256": hashlib.sha256(request["reference"].read_bytes()).hexdigest(),
            "source_duration_seconds": len(source) / 16000,
            "window_processing": window_metadata,
            "reference_duration_seconds": len(reference) / reference_rate,
            "source": str(request["source"]),
            "reference": str(request["reference"]),
            "output": str(output),
            "torch_version": torch.__version__,
            "s3prl_version": importlib.metadata.version("s3prl"),
            "peak_cuda_memory_bytes": torch.cuda.max_memory_allocated() if device == "cuda" else 0,
            "ai_generated": True,
        }
        # Both final artifacts appear only after successful inference and decoding.
        publish_exclusive(temporary_wav, output)
        publish_metadata(metadata, metadata_output)
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    if not isinstance(request, dict):
        raise ValueError("request must be a JSON object")
    metadata = run(request)
    print(json.dumps(metadata, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
