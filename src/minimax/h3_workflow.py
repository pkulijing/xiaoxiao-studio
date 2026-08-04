"""构造 MiniMax H3 的 ComfyUI API 格式工作流。

节点拓扑照搬官方模板 video_minimax_h3_t2v.json 的 subgraph（Comfy-Org 随
comfyui-workflow-templates 一并分发），只是展平成 /prompt 接口要的形式。
"""

from dataclasses import dataclass

# 帧数不能随便填：官方模板用表达式 n + (5 - n % 17) % 17 把用户给的秒数对齐到合法长度，
# 其不变量是 length % 17 == 5。填不满足的值会在采样阶段炸在张量形状上。
_LENGTH_MODULUS = 17
_LENGTH_REMAINDER = 5

# 分辨率需为 32 的倍数（官方模板的 ResolutionSelector 以 32 为步长取整）。
_SIZE_MULTIPLE = 32


def align_length(seconds: float, fps: int = 24) -> int:
    """把「秒」换算成满足 length % 17 == 5 的帧数，与官方模板的表达式等价。"""
    n = max(5, round(seconds * fps))
    return n + (_LENGTH_REMAINDER - n % _LENGTH_MODULUS) % _LENGTH_MODULUS


def align_size(value: int) -> int:
    """把边长向下取整到 32 的倍数，最小 32。"""
    return max(_SIZE_MULTIPLE, (value // _SIZE_MULTIPLE) * _SIZE_MULTIPLE)


@dataclass
class H3TextToVideo:
    """文生视频（含原生音轨）的工作流参数。

    T2V 是 FL2VA 变体在「零图像输入」下的退化形态 —— 与 I2V 共用
    MiniMaxH3ImageToVideo 节点，只是不接 first_frame / last_frame。
    """

    prompt: str
    unet_name: str = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
    clip_name: str = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    video_vae: str = "minimax_h3_video_vae_fp16.safetensors"
    audio_vae: str = "minimax_h3_audio_vae_fp32.safetensors"
    width: int = 864
    height: int = 480
    seconds: float = 2.0
    fps: int = 24
    steps: int = 20
    seed: int = 42
    sampler: str = "res_multistep"
    scheduler: str = "simple"
    weight_dtype: str = "default"
    filename_prefix: str = "video/MiniMax_H3"

    def build(self) -> dict:
        width = align_size(self.width)
        height = align_size(self.height)
        length = align_length(self.seconds, self.fps)

        return {
            "6": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.unet_name, "weight_dtype": self.weight_dtype},
            },
            "13": {
                "class_type": "CLIPLoader",
                # type 必须是 "minimax" —— H3 的文本编码器是 Qwen3-VL，走专属分支。
                "inputs": {"clip_name": self.clip_name, "type": "minimax", "device": "default"},
            },
            "11": {"class_type": "VAELoader", "inputs": {"vae_name": self.video_vae}},
            "24": {"class_type": "VAELoader", "inputs": {"vae_name": self.audio_vae}},
            "104": {
                "class_type": "MiniMaxH3ImageToVideo",
                "inputs": {
                    "clip": ["13", 0],
                    "vae": ["11", 0],
                    "prompt": self.prompt,
                    "width": width,
                    "height": height,
                    "length": length,
                },
            },
            "15": {"class_type": "RandomNoise", "inputs": {"noise_seed": self.seed}},
            "17": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": self.sampler}},
            "9": {
                "class_type": "BasicScheduler",
                "inputs": {
                    "model": ["6", 0],
                    "scheduler": self.scheduler,
                    "steps": self.steps,
                    "denoise": 1.0,
                },
            },
            "16": {
                "class_type": "BasicGuider",
                "inputs": {"model": ["6", 0], "conditioning": ["104", 0]},
            },
            "14": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["15", 0],
                    "guider": ["16", 0],
                    "sampler": ["17", 0],
                    "sigmas": ["9", 0],
                    "latent_image": ["104", 1],
                },
            },
            # 同一份 latent 分别过视频 VAE 与音频 VAE —— H3 的音视频是联合生成的。
            "10": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["11", 0]}},
            "23": {
                "class_type": "VAEDecodeAudio",
                "inputs": {"samples": ["14", 0], "vae": ["24", 0]},
            },
            "91": {
                "class_type": "CreateVideo",
                "inputs": {
                    "images": ["10", 0],
                    "audio": ["23", 0],
                    "fps": float(self.fps),
                    "bit_depth": 8,
                },
            },
            "92": {
                "class_type": "SaveVideo",
                "inputs": {
                    "video": ["91", 0],
                    "filename_prefix": self.filename_prefix,
                    "format": "auto",
                    "codec": "auto",
                },
            },
        }
