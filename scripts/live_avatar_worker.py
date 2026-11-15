"""在各自原生环境中持有Ming或Lite模型，以JSON行协议逐句、逐块交付。"""

import argparse
import importlib
import json
import math
import os
import subprocess
import sys
import time
import traceback
import types
import wave
from collections import deque
from pathlib import Path


class MingEngine:
    def __init__(self, root, request):
        import numpy as np
        import torch

        sys.path.insert(0, str(root / "third_party/ComfyUI"))
        package = types.ModuleType("minimax_live_ming")
        package.__path__ = [str(root / "third_party/ComfyUI-Ming-3-tts")]
        sys.modules[package.__name__] = package
        import folder_paths

        models = root / "models/audio/ming3"
        folder_paths.add_model_folder_path("ming_tts", str(models.parent))
        loader = importlib.import_module(package.__name__ + ".loader")
        self.runtime = importlib.import_module(package.__name__ + ".runtime")
        self.bundle = loader.load_model(models.name, "bf16", "cuda:0", False)
        self.torch, self.np = torch, np
        self.output = Path(request["output"])
        self.instruct = request["instruct"]
        self.language = request.get("language", "Chinese")
        self.reference = []
        self.index = 0
        if request.get("reference"):
            with wave.open(request["reference"], "rb") as stream:
                samples = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2").copy()
                audio = (
                    torch.from_numpy(samples).float().reshape(-1, stream.getnchannels()).T / 32768
                )
                self.reference = [
                    {
                        "audio": {
                            "waveform": audio.unsqueeze(0),
                            "sample_rate": stream.getframerate(),
                        },
                        "text": request["reference_text"],
                    }
                ]

    def run(self, request, emit):
        if request["action"] != "speak":
            raise ValueError("不支持的语音操作")
        text, started = request["text"], time.perf_counter()
        task = "clone" if self.reference else "voice_design"
        values = {"language": self.language} if self.reference else {"style": self.instruct}
        with self.torch.inference_mode():
            result = self.runtime.synthesize(
                self.bundle,
                text,
                task,
                values,
                seed=42 + self.index,
                cfg=2.0,
                flow_steps=10,
                max_steps=750,
                trim=True,
                references=self.reference,
            )
        if not self.reference:
            self.reference = [
                self.runtime.generated_reference(result["waveform"][0], result["sample_rate"], text)
            ]
        array = result["waveform"][0].detach().cpu().T.numpy()
        if not self.np.isfinite(array).all() or not array.size:
            raise ValueError("语音模型输出无效")
        output = self.output / f"speech-{self.index:04}.wav"
        with wave.open(str(output), "wb") as stream:
            stream.setparams(
                (array.shape[1], 2, result["sample_rate"], 0, "NONE", "not compressed")
            )
            stream.writeframes((array.clip(-1, 1) * 32767).astype("<i2").tobytes())
        emit(
            {
                "event": "speech",
                "index": self.index,
                "path": output.name,
                "seconds": len(array) / result["sample_rate"],
                "compute_seconds": time.perf_counter() - started,
            }
        )
        self.index += 1


class VideoEngine:
    def __init__(self, root, request):
        app = root / "third_party/SoulX-FlashHead"
        os.chdir(app)
        sys.path.insert(0, str(app))
        import imageio
        import numpy as np
        import torch
        from flash_head import inference
        from flash_head.utils.cpu_face_handler import CPUFaceHandler
        from PIL import Image

        from minimax.gpu_readiness import comfy_request, ensure_gpu_ready
        from minimax.live_audio import PcmChunks

        face = CPUFaceHandler(min_detection_confidence=0.5)
        try:
            with Image.open(request["image"]) as image:
                boxes, _ = face(np.asarray(image.convert("RGB")))
            if len(boxes) != 1:
                raise ValueError("请使用能检测到一张人脸的清晰单人人像")
        finally:
            face.detector.close()
        ensure_gpu_ready(
            lambda: torch.cuda.mem_get_info()[0],
            lambda: comfy_request("/queue"),
            lambda: comfy_request("/free", {"unload_models": True, "free_memory": True}),
        )
        self.np, self.torch, self.imageio, self.inference = np, torch, imageio, inference
        models = root / "models/SoulX-FlashHead-1_3B"
        self.pipeline = inference.get_pipeline(
            1, str(models), "lite", str(models / "wav2vec2-base-960h")
        )
        inference.get_base_data(self.pipeline, request["image"], 42, False)
        self.params = inference.get_infer_params()
        self.rate, self.fps = self.params["sample_rate"], self.params["tgt_fps"]
        self.frames = self.params["frame_num"] - self.params["motion_frames_num"]
        self.audio = PcmChunks(frames=self.frames, sample_rate=self.rate, fps=self.fps)
        self.cache = deque(
            [0.0] * self.rate * self.params["cached_audio_duration"],
            maxlen=self.rate * self.params["cached_audio_duration"],
        )
        self.output = Path(request["output"])
        self.index, self.buffers, self.speech = 0, [], []
        self.compute = 0

    def run(self, request, emit):
        final = request["action"] == "finish"
        if not final and request["action"] != "push":
            raise ValueError("不支持的视频操作")
        data = b""
        if not final:
            with wave.open(request["audio"], "rb") as stream:
                if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
                    1,
                    2,
                    self.rate,
                ) or stream.getnframes() > 60 * self.rate:
                    raise ValueError("流式语音须为不超过60秒的16kHz单声道PCM16")
                data = stream.readframes(stream.getnframes())
        for pcm, valid in self.audio.feed(data, final=final):
            started = time.perf_counter()
            samples = self.np.frombuffer(pcm, dtype="<i2").astype(self.np.float32) / 32768
            self.cache.extend(samples.tolist())
            end = self.params["cached_audio_duration"] * self.fps
            embedding = self.inference.get_audio_embedding(
                self.pipeline, self.np.asarray(self.cache), end - self.params["frame_num"], end
            )
            video = self.inference.run_pipeline(self.pipeline, embedding)[
                self.params["motion_frames_num"] :
            ]
            frames = math.ceil(valid * self.fps / self.rate)
            self.buffers.append(video[:frames].to("cpu", dtype=self.torch.uint8).numpy())
            self.speech.append(pcm[: valid * 2].ljust(frames * self.rate // self.fps * 2, b"\0"))
            self.torch.cuda.synchronize()
            self.compute += time.perf_counter() - started
            if len(self.buffers) == 3:
                self.save(emit)
        if final and self.buffers:
            self.save(emit)

    def save(self, emit):
        started = time.perf_counter()
        stem = self.output / f"chunk-{self.index:04}"
        silent, audio, video = (stem.with_suffix(ext) for ext in (".silent.mp4", ".wav", ".mp4"))
        frames = sum(len(array) for array in self.buffers)
        with self.imageio.get_writer(
            str(silent), fps=self.fps, codec="libx264", ffmpeg_params=["-bf", "0"]
        ) as writer:
            for array in self.buffers:
                for frame in array:
                    writer.append_data(frame)
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, self.rate, 0, "NONE", "not compressed"))
            stream.writeframes(b"".join(self.speech))
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                str(silent),
                "-i",
                str(audio),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-t",
                str(frames / self.fps),
                "-movflags",
                "+faststart",
                str(video),
            ],
            check=True,
            timeout=30,
        )
        silent.unlink()
        audio.unlink()
        emit(
            {
                "event": "chunk",
                "index": self.index,
                "path": video.name,
                "seconds": frames / self.fps,
                "frames": frames,
                "compute_seconds": self.compute,
                "export_seconds": time.perf_counter() - started,
            }
        )
        self.buffers.clear()
        self.speech.clear()
        self.compute = 0
        self.index += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("speech", "video"), required=True)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    sys.argv = [sys.argv[0]]
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def emit(event):
        protocol.write(json.dumps(event, ensure_ascii=False) + "\n")

    engine = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if engine is None:
                if request.get("action") != "init":
                    raise ValueError("请先初始化模型")
                started = time.perf_counter()
                engine = (MingEngine if args.kind == "speech" else VideoEngine)(args.root, request)
                emit({"event": "initialized", "seconds": time.perf_counter() - started})
            else:
                engine.run(request, emit)
            emit({"event": "done"})
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            emit({"event": "error", "message": str(error)[:500]})
            break
    protocol.close()


if __name__ == "__main__":
    main()
