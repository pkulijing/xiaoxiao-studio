"""将官方HeartMuLa worker接入既有ComfyUI队列；其余音乐模型使用原生节点。"""

import array
import json
import sys
import tempfile
import wave
from pathlib import Path

import comfy.model_management
import folder_paths
import torch

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "src"))


def runtime_file():
    from minimax.repo_paths import main_checkout

    return main_checkout(REPO) / "third_party/music/runtime.json"


def ready():
    try:
        config = json.loads(runtime_file().read_text())["heartmula3"]
        return config.get("ready") and all(
            Path(config[key]).is_file() for key in ("python", "worker")
        )
    except (OSError, KeyError, ValueError):
        return False


class MinimaxHeartMuLa:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "caption": ("STRING", {"multiline": True}),
                "lyrics": ("STRING", {"multiline": True}),
                "seconds": ("INT", {"default": 172, "min": 30, "max": 180}),
                "seed": ("INT", {"default": 43, "min": 0, "max": 2**32 - 1}),
                "ready": (["verified"] if ready() else [],),
            }
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate"
    CATEGORY = "minimax/music"

    def generate(self, caption, lyrics, seconds, seed, ready):
        from minimax.audio_runtime import AudioRunner

        comfy.model_management.unload_all_models()
        comfy.model_management.soft_empty_cache()
        with tempfile.TemporaryDirectory(
            prefix="minimax-music-", dir=folder_paths.get_temp_directory()
        ) as temporary:
            output = AudioRunner(runtime_file()).run(
                "heartmula3",
                {"text": lyrics, "caption": caption, "seconds": seconds, "seed": seed},
                Path(temporary),
                timeout=3600,
                interrupt=comfy.model_management.throw_exception_if_processing_interrupted,
            )
            with wave.open(str(output), "rb") as stream:
                if (
                    stream.getsampwidth() != 2
                    or stream.getnchannels() != 2
                    or stream.getframerate() != 48000
                ):
                    raise ValueError("HeartMuLa必须输出48kHz立体声PCM16")
                values = array.array("h", stream.readframes(stream.getnframes()))
            waveform = (
                torch.tensor(values, dtype=torch.float32).reshape(-1, 2).T.unsqueeze(0) / 32768
            )
            return ({"waveform": waveform, "sample_rate": 48000},)


NODE_CLASS_MAPPINGS = {"MinimaxHeartMuLa": MinimaxHeartMuLa}
NODE_DISPLAY_NAME_MAPPINGS = {"MinimaxHeartMuLa": "HeartMuLa 3B · 本地音乐"}
