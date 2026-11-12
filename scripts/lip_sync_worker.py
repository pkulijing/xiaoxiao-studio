#!/usr/bin/env python3
"""在外部应用环境中复用官方 SoulX Pro；空闲卸载权重并在超时后退出。"""

import argparse
import json
import os
import select
import sys
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace


class FlashHeadEngine:
    def __init__(self, app, models):
        os.chdir(app)
        sys.path.insert(0, str(app))
        import flash_head.inference as inference
        import generate_video
        import torch
        from flash_head.utils.cpu_face_handler import CPUFaceHandler

        self.native = generate_video
        self.infer_params = inference.infer_params
        self.torch = torch
        self.models = models
        self.pipeline = None
        self.load_seconds = 0
        self.face = CPUFaceHandler(min_detection_confidence=0.5)
        self.native_get_pipeline = generate_video.get_pipeline
        generate_video.get_pipeline = self.get_pipeline

    def get_pipeline(self, **kwargs):
        started = time.perf_counter()
        if self.pipeline is None:
            self.pipeline = self.native_get_pipeline(**kwargs)
            self.torch.cuda.synchronize()
            self.load_seconds = time.perf_counter() - started
        else:
            for module in self.modules():
                module.to(self.pipeline.device)
            self.load_seconds = 0
        return self.pipeline

    def modules(self):
        return self.pipeline.model, self.pipeline.vae.model, self.pipeline.audio_encoder

    def generate(self, request, width, height):
        from minimax.lip_sync_geometry import LipSyncGeometry

        LipSyncGeometry.required_memory(width, height)
        previous = self.infer_params["width"], self.infer_params["height"]
        self.infer_params.update(width=width, height=height)
        try:
            self.native.generate(
                SimpleNamespace(
                    ckpt_dir=str(self.models),
                    wav2vec_dir=str(self.models / "wav2vec2-base-960h"),
                    model_type="pro",
                    cond_image=request["image"],
                    cond_image_dir=None,
                    audio_path=request["audio"],
                    save_file=request["output"],
                    base_seed=42,
                    use_face_crop=False,
                    audio_encode_mode="stream",
                )
            )
        finally:
            self.infer_params.update(width=previous[0], height=previous[1])

    def run(self, request):
        import numpy as np
        from loguru import logger
        from PIL import Image

        with Image.open(request["image"]) as picture:
            width, height = picture.size
            if (request.get("width"), request.get("height")) != (width, height):
                raise ValueError("输入图片与请求推理画布尺寸不符")
            boxes, _scores = self.face(np.array(picture.convert("RGB")))
        if len(boxes) != 1:
            raise ValueError("请使用能检测到一张人脸的清晰单人人像；当前图片检测不到人脸或包含多人")
        # 与主站共享显卡：只释放已确认空闲的 ComfyUI 模型缓存。
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from minimax.gpu_readiness import comfy_request, ensure_gpu_ready
        from minimax.lip_sync_geometry import LipSyncGeometry

        ensure_gpu_ready(
            lambda: self.torch.cuda.mem_get_info()[0],
            lambda: comfy_request("/queue"),
            lambda: comfy_request("/free", {"unload_models": True, "free_memory": False}),
            required_bytes=LipSyncGeometry.required_memory(width, height),
        )
        self.torch.cuda.reset_peak_memory_stats()
        logger.remove()
        logger.add(sys.stderr, level="INFO")
        started = time.perf_counter()
        self.generate(request, width, height)
        self.torch.cuda.synchronize()
        peak = self.torch.cuda.max_memory_allocated()
        for module in self.modules():
            module.to("cpu")
        self.torch.cuda.synchronize()
        self.torch.cuda.empty_cache()
        return {
            "worker_pid": os.getpid(),
            "inference_seconds": time.perf_counter() - started,
            "model_load_seconds": self.load_seconds,
            "peak_allocated_bytes": peak,
            "idle_allocated_bytes": self.torch.cuda.memory_allocated(),
            "idle_reserved_bytes": self.torch.cuda.memory_reserved(),
        }

    def close(self):
        self.face.detector.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--idle-timeout", type=float, default=60)
    args = parser.parse_args()
    # C/CUDA 扩展和上游子进程也可能写 fd 1；协议使用单独的原 stdout 副本。
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    engine = None
    try:
        while select.select([sys.stdin], [], [], args.idle_timeout)[0]:
            line = sys.stdin.readline()
            if not line:
                break
            try:
                command = json.loads(line)
                request = json.loads(Path(command["config"]).read_text())
                protocol.write(json.dumps({"event": "accepted"}) + "\n")
                with Path(request["log"]).open("w") as log:
                    try:
                        if engine is None:
                            engine = FlashHeadEngine(args.app.resolve(), args.models.resolve())
                        with redirect_stdout(log), redirect_stderr(log):
                            result = engine.run(request)
                    except Exception:
                        traceback.print_exc(file=log)
                        raise
                protocol.write(json.dumps({"ok": True, **result}) + "\n")
            except Exception as error:
                protocol.write(json.dumps({"ok": False, "error": str(error)[:1000]}) + "\n")
                break
    finally:
        if engine:
            engine.close()
        protocol.close()


if __name__ == "__main__":
    main()
