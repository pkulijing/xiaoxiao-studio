"""使用 ComfyUI 原生 SenseNova 节点生成、编辑并至多自修正一次。"""

import math
import re
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass
class SenseNovaWorkflow:
    prompt: str
    image: str | None = None
    reference: str | None = None
    width: int = 1024
    height: int = 1024
    preserve_input_aspect: bool = True
    seed: int = 42
    fast: bool = True
    self_correction: bool = False
    filename_prefix: str = "image/SenseNova"

    @staticmethod
    def _safe_path(value, *, image=False):
        if not isinstance(value, str):
            return False
        value = value.removesuffix(" [output]") if image else value
        return (
            bool(re.fullmatch(r"[A-Za-z0-9_./-]+", value))
            and not PurePosixPath(value).is_absolute()
            and all(part not in {"", ".", ".."} for part in value.split("/"))
        )

    def build(self):
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("请填写画面描述或编辑指令")
        if any(type(side) is not int or side <= 0 for side in (self.width, self.height)):
            raise ValueError("图片宽高必须为正整数")
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("seed 必须为 0 至 2^64-1 的整数")
        if type(self.fast) is not bool or type(self.self_correction) is not bool:
            raise ValueError("快速模式和自修正必须为布尔值")
        if not self._safe_path(self.filename_prefix):
            raise ValueError("输出路径必须是安全相对路径")
        if self.reference is not None and self.image is None:
            raise ValueError("请先选择需要编辑的图片")
        images = [v for v in (self.image, self.reference) if v is not None]
        if any(not self._safe_path(v, image=True) for v in images):
            raise ValueError("图片路径必须是安全相对路径")
        ratio = self.width / self.height
        width = max(32, round(math.sqrt(4 * 1024**2 * ratio) / 32) * 32)
        height = max(32, round(math.sqrt(4 * 1024**2 / ratio) / 32) * 32)
        if max(width, height) > 4096:
            raise ValueError("图片比例超出 SenseNova 支持范围")
        graph = {}

        def node(name, kind, **inputs):
            graph[name] = {"class_type": kind, "inputs": inputs}
            return [name, 0]

        model = node(
            "checkpoint",
            "CheckpointLoaderSimple",
            ckpt_name="sensenova_u1.6_8b_mot_int8_convrot.safetensors",
        )
        clip, vae = ["checkpoint", 1], ["checkpoint", 2]
        if self.fast:
            model = node(
                "lora",
                "LoraLoaderModelOnly",
                model=model,
                lora_name="sensenova_u1.6_8b_mot_8step_lora_bf16.safetensors",
                strength_model=1.0,
            )
        positive = node("positive", "CLIPTextEncode", clip=clip, text=self.prompt.strip())
        negative = node("negative", "CLIPTextEncode", clip=clip, text="")
        references = {}
        for index, image in enumerate(images, 1):
            loaded = node(f"image{index}", "LoadImage", image=image)
            scaled = node(
                f"resize{index}",
                "ResizeImageMaskNode",
                input=loaded,
                resize_type="scale total pixels",
                **{"resize_type.megapixels": 4},
                scale_method="area",
            )
            aligned = node(
                f"align{index}",
                "ResizeImageMaskNode",
                input=scaled,
                resize_type="scale to multiple",
                **{"resize_type.multiple": 32},
                scale_method="lanczos",
            )
            references[f"images.image_{index}"] = aligned
        if references:
            positive = node(
                "references",
                "HiDreamO1ReferenceImages",
                positive=positive,
                negative=negative,
                **references,
            )
            negative = ["references", 1]
            if self.preserve_input_aspect:
                node("size", "GetImageSize", image=["align1", 0])
                width, height = ["size", 0], ["size", 1]
        latent = node(
            "latent", "EmptyHiDreamO1LatentImage", width=width, height=height, batch_size=1
        )
        node(
            "condition",
            "SenseNovaConditioning",
            clip=clip,
            conditioning=positive,
            negative=negative,
            task="self-correction" if self.self_correction else "image",
            max_tokens=1024,
        )

        def sample(name, condition, seed):
            return node(
                name,
                "KSampler",
                model=model,
                positive=[condition, 0],
                negative=[condition, 2],
                latent_image=latent,
                seed=seed,
                steps=8 if self.fast else 50,
                cfg=1.0 if self.fast else 4.0,
                sampler_name="euler",
                scheduler="simple",
                denoise=1.0,
            )

        final = sample("sample", "condition", self.seed)
        if self.self_correction:
            node(
                "review",
                "SenseNovaConditioning",
                clip=clip,
                conditioning=["condition", 0],
                negative=["condition", 2],
                task="self-correction",
                **{"task.samples": final},
                max_tokens=1024,
            )
            corrected = sample("corrected", "review", (self.seed + 1) % 2**64)
            # 原生 lazy switch 仅在模型请求重画时执行第二个 KSampler。
            final = node(
                "final", "ComfySwitchNode", switch=["review", 3], on_false=final, on_true=corrected
            )
        decoded = node("decode", "VAEDecode", samples=final, vae=vae)
        node("save", "SaveImage", images=decoded, filename_prefix=self.filename_prefix)
        return graph
