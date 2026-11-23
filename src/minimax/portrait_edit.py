"""构造「人像 + 文字指令 → 这个人做某事」的 ComfyUI API 格式工作流。

节点拓扑对应官方模板 `qwen_image_edit_i2i.json` 的 subgraph，展平成 `/prompt` 接口
要的形式。两条默认值与模板不同，依据都是实测：

1. **默认走 Lightning 4 步**。模板内建了这条分支，但开关（提升到 subgraph 实例节点上的
   widget）一直是 `False`，于是走 40 步。同图同 prompt 同 seed 实测 55.1 s → 5.0 s，
   画质与身份保持无肉眼可见劣化。

2. **生成尺寸按面积解，不用输入图的原始尺寸**。理由见 `portrait_size.solve_size()`：
   与模型归一化参考图用的面积对齐，且支持任意宽高比。

**模板里的 `FluxKontextImageScale` 没有出现在这里**，是有意的：它把尺寸吸附到 Flux
Kontext 的 17 档离散表，会把 16:9 改成 1.851。本模块改用按面积求解，宽高比保住。
"""

import json
from dataclasses import dataclass
from pathlib import Path

from minimax.portrait_size import solve_size

__all__ = [
    "DEFAULT_PROPORTION_GUARD",
    "I2V_DELIVER_SIZE",
    "LANDSCAPE_16_9",
    "PORTRAIT_2_3",
    "PORTRAIT_3_4",
    "PortraitEdit",
]

# 追加到正向 prompt 尾部，压制全身构图下的腿部比例失真。
#
# 失真的诱因是 prompt 内容而非分辨率：腿部轮廓被衣物遮挡（长大衣之类）叠加大步幅动作
# 时，模型缺少结构约束，比例就飘。实测同一档同 20 个 seed，「长大衣 + 走路」约 10/20
# 腿部明显过长，加上这句后降到 0–1/20。
#
# **代价是构图趋于保守**——模型靠选择更安全的姿态来满足约束，而不是学会把大步幅画对。
# 要大动作幅度时把 `proportion_guard` 传 None 关掉它。
#
# 句尾那半句提到 walking，是因为验证时用的就是行走场景，原文照录未作改写；跑跳类场景
# 可传入自己的措辞覆盖。
DEFAULT_PROPORTION_GUARD = (
    "Natural human body proportions, realistic leg length relative to torso, normal walking stride."
)

PORTRAIT_3_4 = 3 / 4
PORTRAIT_2_3 = 2 / 3
LANDSCAPE_16_9 = 16 / 9

# 项目贯穿全链路的安全档。横版走「按 1368×768 生成 → 缩到这个尺寸」，
# 而不是直接按它生成——实测直接按 1024×576 生成时模型倾向远景构图，人物只占约半幅高、
# 细节明显更少。
I2V_DELIVER_SIZE = (1024, 576)

# 官方模板 subgraph 里的定值，改动会显著改变出图，不要「顺手调调看」。
_SHIFT = 3.1
_CFGNORM_STRENGTH = 1.0

_FAST_STEPS, _FAST_CFG = 4, 1.0
_SLOW_STEPS, _SLOW_CFG = 40, 3.0


@dataclass(frozen=True)
class QwenEditProfile:
    shift: float = _SHIFT
    fast_steps: int = _FAST_STEPS
    fast_cfg: float = _FAST_CFG
    slow_steps: int = _SLOW_STEPS
    slow_cfg: float = _SLOW_CFG
    task_lora: str | None = None
    task_lora_strength: float = 1.0
    pre_cfg: bool | None = None
    resize_input: bool = True
    reference_method: str | None = None


@dataclass
class PortraitEdit:
    """一次人像编辑生成的参数。

    Attributes:
        image: ComfyUI 图片相对路径，可用 ` [output]` 后缀引用输出目录。
        prompt: 描述「这个人在做什么」的指令。
        aspect_ratio: 生成画幅的宽高比，默认竖版 3:4。
        target_area: 生成面积，默认 1024²，与模型归一化参考图用的面积一致。留出这个
            口子是为了能做面积维度的对照实验，日常不必动。
        deliver_size: 出图后二次缩放到的尺寸；`None` 表示不缩。横版接 I2V 时传
            `I2V_DELIVER_SIZE`——生成与交付分离，是为了让生成阶段拿到更高分辨率，
            实测比直接按 1024×576 生成的人物更大、细节更丰富。
        fast: `True` 走 Lightning 4 步，`False` 走 40 步。
        proportion_guard: 追加到正向 prompt 尾部的比例约束词；`None` 关闭。
    """

    image: str
    prompt: str
    aspect_ratio: float = PORTRAIT_3_4
    target_area: int = 1024**2
    deliver_size: tuple[int, int] | None = None
    fast: bool = True
    seed: int = 42
    proportion_guard: str | None = DEFAULT_PROPORTION_GUARD
    negative_prompt: str = ""
    filename_prefix: str = "portrait"
    unet_name: str = "qwen_image_edit_2511_int8_convrot.safetensors"
    clip_name: str = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
    vae_name: str = "qwen_image_vae.safetensors"
    lora_name: str = "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"
    lora_strength: float = 1.0
    sampler: str = "euler"
    scheduler: str = "simple"
    reference: str | None = None
    reference_only: bool = False
    profile: QwenEditProfile = QwenEditProfile()

    @classmethod
    def for_head_swap(
        cls, repo_root: Path, *, image: str, reference: str, prompt: str = "", **kwargs
    ):
        # 保留已验证的 BFS 任务 LoRA、采样档位和节点次序，生成图仍由 build 共用。
        ui = json.loads((repo_root / "configs/workflows/qwen_bfs_head_swap.json").read_text())
        v = {str(node["id"]): node["widgets_values"] for node in ui["nodes"]}
        return cls(
            image=image,
            reference=reference,
            prompt=v["30"][0] + ("\n" + prompt if prompt else ""),
            negative_prompt=v["31"][0],
            unet_name=v["10"][0],
            clip_name=v["11"][0],
            vae_name=v["12"][0],
            lora_name=v["16"][0],
            lora_strength=v["16"][1],
            sampler=v["40"][4],
            scheduler=v["40"][5],
            profile=QwenEditProfile(
                shift=v["14"][0],
                fast_steps=v["23"][0],
                fast_cfg=v["26"][0],
                slow_steps=v["22"][0],
                slow_cfg=v["25"][0],
                task_lora=v["13"][0],
                task_lora_strength=v["13"][1],
                pre_cfg=v["15"][1],
                resize_input=False,
                reference_method=v["32"][0],
            ),
            proportion_guard=None,
            **kwargs,
        )

    def build(self) -> dict:
        """展开成 `/prompt` 接口要的节点图。"""
        if not self.image.strip():
            raise ValueError("image 不能为空")
        if not self.prompt.strip():
            # 空 prompt 不会报错，模型会原样重绘输入图——白跑一次且看不出哪里错了。
            raise ValueError("prompt 不能为空")

        prompt = self.prompt
        if self.proportion_guard:
            prompt = f"{prompt} {self.proportion_guard}"

        width, height = solve_size(self.aspect_ratio, self.target_area)
        steps, cfg = (
            (self.profile.fast_steps, self.profile.fast_cfg)
            if self.fast
            else (self.profile.slow_steps, self.profile.slow_cfg)
        )

        g: dict[str, dict] = {
            "unet": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.unet_name, "weight_dtype": "default"},
            },
            "clip": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": self.clip_name, "type": "qwen_image", "device": "default"},
            },
            "vae": {"class_type": "VAELoader", "inputs": {"vae_name": self.vae_name}},
            "load": {"class_type": "LoadImage", "inputs": {"image": self.image, "upload": "image"}},
            "resize": {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["load", 0],
                    "upscale_method": "lanczos",
                    "width": width,
                    "height": height,
                    "crop": "center",
                },
            },
            "shift": {
                "class_type": "ModelSamplingAuraFlow",
                "inputs": {"model": ["unet", 0], "shift": self.profile.shift},
            },
            "cfgnorm": {
                "class_type": "CFGNorm",
                "inputs": {"model": ["shift", 0], "strength": _CFGNORM_STRENGTH},
            },
            "positive": {
                "class_type": "TextEncodeQwenImageEditPlus",
                "inputs": {
                    "clip": ["clip", 0],
                    "prompt": prompt,
                    "vae": ["vae", 0],
                    "image1": ["resize", 0],
                },
            },
            "negative": {
                "class_type": "TextEncodeQwenImageEditPlus",
                "inputs": {
                    "clip": ["clip", 0],
                    "prompt": self.negative_prompt,
                    "vae": ["vae", 0],
                    "image1": ["resize", 0],
                },
            },
            "latent": {
                "class_type": "VAEEncode",
                "inputs": {"pixels": ["resize", 0], "vae": ["vae", 0]},
            },
            "sample": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["cfgnorm", 0],
                    "positive": ["positive", 0],
                    "negative": ["negative", 0],
                    "latent_image": ["latent", 0],
                    "seed": self.seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": self.sampler,
                    "scheduler": self.scheduler,
                    "denoise": 1.0,
                },
            },
            "decode": {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]},
            },
        }

        if self.reference_only or not self.profile.resize_input:
            del g["resize"]
            for key in ("positive", "negative"):
                g[key]["inputs"]["image1"] = ["load", 0]
            g["latent"]["inputs"]["pixels"] = ["load", 0]
        if self.reference_only:
            g["latent"] = {
                "class_type": "EmptySD3LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            }
        if self.reference is not None:
            g["reference"] = {"class_type": "LoadImage", "inputs": {"image": self.reference}}
            for key in ("positive", "negative"):
                g[key]["inputs"]["image2"] = ["reference", 0]
        if self.profile.pre_cfg is not None:
            g["cfgnorm"]["inputs"]["pre_cfg"] = self.profile.pre_cfg
        if self.profile.task_lora:
            g["task_lora"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": ["unet", 0],
                    "lora_name": self.profile.task_lora,
                    "strength_model": self.profile.task_lora_strength,
                },
            }
            g["shift"]["inputs"]["model"] = ["task_lora", 0]
        if self.profile.reference_method:
            for key in ("positive", "negative"):
                name = key + "_refs"
                g[name] = {
                    "class_type": "FluxKontextMultiReferenceLatentMethod",
                    "inputs": {
                        "conditioning": [key, 0],
                        "reference_latents_method": self.profile.reference_method,
                    },
                }
                g["sample"]["inputs"][key] = [name, 0]
        if self.fast:
            # BFS 已验证的 Lightning 在 guidance 后；普通编辑保持原来的位置。
            source = "cfgnorm" if self.profile.task_lora else "unet"
            g["lora"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": [source, 0],
                    "lora_name": self.lora_name,
                    "strength_model": self.lora_strength,
                },
            }
            if self.profile.task_lora:
                g["sample"]["inputs"]["model"] = ["lora", 0]
            else:
                g["shift"]["inputs"]["model"] = ["lora", 0]

        save_from = "decode"
        if self.deliver_size is not None:
            dw, dh = self.deliver_size
            g["deliver"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["decode", 0],
                    "upscale_method": "lanczos",
                    "width": dw,
                    "height": dh,
                    "crop": "center",
                },
            }
            save_from = "deliver"

        g["save"] = {
            "class_type": "SaveImage",
            "inputs": {"images": [save_from, 0], "filename_prefix": self.filename_prefix},
        }
        return g
