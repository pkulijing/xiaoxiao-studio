"""本项目独立环境语音节点，按 ComfyUI 队列执行并输出标准 AUDIO。"""

import array
import sys
import tempfile
import wave
from pathlib import Path

import comfy.model_management
import folder_paths
import numpy as np
import torch

REPO = Path(__file__).resolve().parents[3]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))


def write_wav(audio, path):
    waveform = audio["waveform"].detach().cpu()
    if waveform.ndim != 3 or waveform.shape[0] != 1:
        raise ValueError("语音节点仅接受一段音频")
    values = waveform[0].transpose(0, 1).numpy()
    if not np.isfinite(values).all():
        raise ValueError("音频包含无效采样")
    with wave.open(str(path), "wb") as handle:
        handle.setparams(
            (values.shape[1], 2, int(audio["sample_rate"]), 0, "NONE", "not compressed")
        )
        handle.writeframes((values.clip(-1, 1) * 32767).astype("<i2").tobytes())


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2:
            raise ValueError("worker 输出必须为 PCM16 WAV")
        values = array.array("h", handle.readframes(handle.getnframes()))
        samples = torch.tensor(values, dtype=torch.float32).reshape(-1, handle.getnchannels())
        return {
            "waveform": samples.transpose(0, 1).unsqueeze(0) / 32768,
            "sample_rate": handle.getframerate(),
        }


class MinimaxSpeech:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio_model": (["ming3", "breeze2", "voxcpm2", "meanvc2"],),
                "text": ("STRING", {"multiline": True, "default": ""}),
                "language": (["Chinese", "English", "Auto"],),
                "instruct": ("STRING", {"multiline": True, "default": ""}),
                "reference_text": ("STRING", {"multiline": True, "default": ""}),
                "seed": ("INT", {"default": 42, "min": 0, "max": 2**32 - 1}),
            },
            "optional": {"source": ("AUDIO",), "reference": ("AUDIO",)},
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate"
    CATEGORY = "minimax/audio"

    def generate(
        self,
        audio_model,
        text,
        language,
        instruct,
        reference_text,
        seed,
        source=None,
        reference=None,
    ):
        from minimax.audio_runtime import AudioRunner
        from minimax.audio_workflow import runtime_file

        # 仅在本节点已取得队列执行权后卸载；不在 HTTP 提交阶段清空其他任务模型。
        comfy.model_management.unload_all_models()
        comfy.model_management.soft_empty_cache()
        with tempfile.TemporaryDirectory(
            prefix="minimax-audio-", dir=folder_paths.get_temp_directory()
        ) as temp:
            folder = Path(temp)
            request = {
                "text": text,
                "language": language,
                "instruct": instruct,
                "reference_text": reference_text,
                "seed": seed,
                "conversion_mode": "preserve",
            }
            for name, audio in (("source", source), ("reference", reference)):
                if audio is not None:
                    path = folder / f"{name}.wav"
                    write_wav(audio, path)
                    request[name] = str(path)
            output = AudioRunner(runtime_file(REPO)).run(
                audio_model,
                request,
                folder,
                interrupt=comfy.model_management.throw_exception_if_processing_interrupted,
            )
            return (read_wav(output),)


class MinimaxSaveAudio:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("AUDIO",),
                "filename_prefix": ("STRING", {"default": "audio/Minimax"}),
            }
        }

    RETURN_TYPES = ()
    OUTPUT_NODE = True
    FUNCTION = "save"
    CATEGORY = "minimax/audio"

    def save(self, audio, filename_prefix):
        directory, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, folder_paths.get_output_directory()
        )
        filename = f"{filename}_{counter:05}_.wav"
        path = Path(directory) / filename
        with path.open("xb"):
            pass
        try:
            write_wav(audio, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {"ui": {"audio": [{"filename": filename, "subfolder": subfolder, "type": "output"}]}}


NODE_CLASS_MAPPINGS = {"MinimaxSpeech": MinimaxSpeech, "MinimaxSaveAudio": MinimaxSaveAudio}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MinimaxSpeech": "本地语音生成 / 换声",
    "MinimaxSaveAudio": "保存语音 WAV",
}
