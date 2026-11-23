"""将已验证的生成参数封装为仅保存最终图片或视频的固定 API 图。"""

import json
import re
from pathlib import Path, PurePosixPath

from minimax.h3_head_swap import HeadSwapWorkflow
from minimax.h3_workflow import H3TextToVideo
from minimax.head_swap_media import VideoInfo
from minimax.portrait_edit import PortraitEdit


class MobileWorkflows:
    ASPECTS = {
        "square": (1024, 1024),
        "landscape": (1024, 576),
        "portrait": (768, 1024),
    }

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root

    def build(
        self,
        workflow: str,
        *,
        prompt: str,
        aspect: str = "square",
        seed: int = 42,
        target: str | None = None,
        reference: str | None = None,
        fast: bool = True,
        edit_model: str = "qwen",
        seconds: int = 5,
        target_size: tuple[int, int] | None = None,
        video_info: VideoInfo | None = None,
        audio_model: str = "ming3",
        language: str = "Chinese",
        voice: str = "",
        instruct: str = "",
        reference_text: str = "",
        conversion_mode: str = "preserve",
        music_mode: str = "song",
        music_engine: str = "heartmula3",
        music_seconds: int = 60,
        lyrics: str = "",
        bpm: int = 120,
        music_language: str = "zh",
        music_key: str = "C major",
        music_timesignature: str = "4",
        prefix: str,
    ) -> dict:
        self.validate_edit_model(workflow, edit_model)
        if workflow == "music":
            from minimax.music_workflow import MusicWorkflow

            return MusicWorkflow().build(
                prompt=prompt,
                seed=seed,
                prefix=prefix,
                music_mode=music_mode,
                music_engine=music_engine,
                music_seconds=music_seconds,
                lyrics=lyrics,
                bpm=bpm,
                music_language=music_language,
                music_key=music_key,
                music_timesignature=music_timesignature,
            )
        if workflow in {"tts", "voice_convert"}:
            from minimax.audio_workflow import AudioWorkflow

            return AudioWorkflow(self.repo_root).build(
                workflow,
                prompt=prompt,
                audio_model=audio_model,
                language=language,
                voice=voice,
                instruct=instruct,
                reference_text=reference_text,
                conversion_mode=conversion_mode,
                target=target,
                reference=reference,
                seed=seed,
                prefix=prefix,
            )
        if workflow not in {"moss", "h3_image", "z_image", "qwen", "i2i", "i2v", "video_head_swap"}:
            raise ValueError("不支持的工作流")
        if aspect not in self.ASPECTS:
            raise ValueError("请选择方图、横图或竖图")
        if type(seed) is not int or not 0 <= seed < 2**64:
            raise ValueError("seed 必须为 0 至 2^64-1 的整数")
        if not isinstance(prompt, str):
            raise ValueError("提示词必须为文本")
        if type(fast) is not bool:
            raise ValueError("快速模式必须为布尔值")
        self._validate_path(prefix)
        if workflow == "h3_image":
            from minimax.h3_image_workflow import H3ImageWorkflow

            width, height = self.ASPECTS[aspect]
            return H3ImageWorkflow(
                self.repo_root,
                prompt=prompt,
                width=width,
                height=height,
                seed=seed,
                filename_prefix=prefix,
            ).build()
        if workflow == "z_image":
            if not prompt.strip():
                raise ValueError("请填写画面描述")
            width, height = self.ASPECTS[aspect]
            return {
                "1": {
                    "class_type": "UNETLoader",
                    "inputs": {
                        "unet_name": "z_image_turbo_int8_convrot.safetensors",
                        "weight_dtype": "default",
                    },
                },
                "2": {
                    "class_type": "CLIPLoader",
                    "inputs": {
                        "clip_name": "qwen_3_4b_fp8_mixed.safetensors",
                        "type": "lumina2",
                        "device": "default",
                    },
                },
                "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
                "4": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"clip": ["2", 0], "text": prompt.strip()},
                },
                "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
                "latent": {
                    "class_type": "EmptySD3LatentImage",
                    "inputs": {"width": width, "height": height, "batch_size": 1},
                },
                "sampling": {
                    "class_type": "ModelSamplingAuraFlow",
                    "inputs": {"model": ["1", 0], "shift": 3.0},
                },
                "6": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": ["sampling", 0],
                        "positive": ["4", 0],
                        "negative": ["5", 0],
                        "latent_image": ["latent", 0],
                        "seed": seed,
                        "steps": 8,
                        "cfg": 1.0,
                        "sampler_name": "res_multistep",
                        "scheduler": "simple",
                        "denoise": 1.0,
                    },
                },
                "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
                "8": {
                    "class_type": "SaveImage",
                    "inputs": {"images": ["7", 0], "filename_prefix": prefix},
                },
            }
        if workflow == "moss":
            if not prompt.strip():
                raise ValueError("请填写画面描述")
            graph = json.loads(
                (self.repo_root / "configs/moss_benchmark/A-seed42-api.json").read_text()
            )
            width, height = self.ASPECTS[aspect]
            graph["4"]["inputs"]["text"] = prompt.strip()
            graph["6"]["inputs"].update(width=width, height=height)
            graph["7"]["inputs"]["seed"] = seed
            graph["9"]["inputs"]["filename_prefix"] = prefix
            return graph
        self._validate_image_path(target)
        if workflow == "video_head_swap":
            self._validate_image_path(reference)
            return self._head_swap(prompt, seed, target, reference, video_info, prefix)
        if workflow in {"i2i", "i2v"}:
            if not prompt.strip():
                raise ValueError("请填写编辑指令或视频描述")
            if (
                not isinstance(target_size, tuple)
                or len(target_size) != 2
                or any(type(side) is not int or side <= 0 for side in target_size)
            ):
                raise ValueError("输入图片尺寸必须为正整数宽高")
            width, height = target_size
            if workflow == "i2i":
                if edit_model == "h3_image":
                    from minimax.h3_image_workflow import H3ImageWorkflow

                    if reference is not None:
                        self._validate_image_path(reference)
                    return H3ImageWorkflow(
                        self.repo_root,
                        image=target,
                        reference=reference,
                        prompt=prompt,
                        width=width,
                        height=height,
                        seed=seed,
                        filename_prefix=prefix,
                    ).build()
                if edit_model == "moss":
                    from minimax.moss_edit import MossEdit

                    return MossEdit(
                        image=target,
                        prompt=prompt.strip(),
                        width=width,
                        height=height,
                        seed=seed,
                        filename_prefix=prefix,
                    ).build()
                return PortraitEdit(
                    image=target,
                    prompt=prompt.strip(),
                    aspect_ratio=width / height,
                    fast=fast,
                    seed=seed,
                    proportion_guard=None,
                    filename_prefix=prefix,
                ).build()
            if type(seconds) is not int or not 2 <= seconds <= 8:
                raise ValueError("视频时长必须为 2 至 8 秒的整数")
            return self._i2v(prompt.strip(), seed, target, target_size, seconds, prefix)
        self._validate_image_path(reference)
        if edit_model == "h3_image":
            from minimax.h3_image_workflow import H3ImageWorkflow

            return H3ImageWorkflow(
                self.repo_root,
                image=target,
                reference=reference,
                prompt=(
                    "Replace the entire head of the person in Picture 1 with the identity from "
                    "Picture 2, including face, hair and head shape. Preserve the body, pose, "
                    "clothing, background, lighting and composition of Picture 1. Match the "
                    "head angle, scale and skin tone naturally. Do not copy the pose, clothing "
                    "or background from Picture 2. Output one coherent image without duplicates."
                ),
                seed=seed,
                filename_prefix=prefix,
            ).build()
        return self._qwen(prompt.strip(), seed, target, reference, fast, prefix)

    @staticmethod
    def validate_edit_model(workflow: str, edit_model: str) -> None:
        if not isinstance(edit_model, str) or edit_model not in {"qwen", "moss", "h3_image"}:
            raise ValueError("编辑模型必须选择千问、MOSS 或 H3-Image")
        if workflow == "qwen" and edit_model == "moss":
            raise ValueError("图片换头支持千问或 H3-Image")
        if workflow not in {"i2i", "qwen"} and edit_model != "qwen":
            raise ValueError("仅图片编辑支持选择编辑模型")

    @classmethod
    def _validate_image_path(cls, value: str | None) -> None:
        # ComfyUI LoadImage 原生支持从输出目录读取，避免复制已有资产。
        if isinstance(value, str) and value.endswith(" [output]"):
            value = value.removesuffix(" [output]")
        cls._validate_path(value)

    @staticmethod
    def _validate_path(value: str | None) -> None:
        # SaveImage 会解释百分号模板；这里只接受由服务生成的相对路径。
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", value)
            or PurePosixPath(value).is_absolute()
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            raise ValueError("图片路径必须是受限目录中的安全相对路径")

    @staticmethod
    def _i2v(
        prompt: str,
        seed: int,
        target: str,
        target_size: tuple[int, int],
        seconds: int,
        prefix: str,
    ) -> dict:
        scale = min(1.0, 1024 / max(target_size))
        # 与上传时的整数像素缩放一致，再按最近 32 倍数对齐，平手向上。
        width, height = (max(32, ((round(side * scale) + 16) // 32) * 32) for side in target_size)
        graph = H3TextToVideo(
            prompt=prompt,
            seed=seed,
            width=width,
            height=height,
            seconds=seconds,
            fps=24,
            steps=20,
            filename_prefix=prefix,
        ).build()
        graph.update(
            {
                "load": {"class_type": "LoadImage", "inputs": {"image": target}},
                "resize": {
                    "class_type": "ImageScale",
                    "inputs": {
                        "image": ["load", 0],
                        "upscale_method": "lanczos",
                        "width": width,
                        "height": height,
                        "crop": "disabled",
                    },
                },
                "trim_frames": {
                    "class_type": "ImageFromBatch",
                    "inputs": {"image": ["10", 0], "batch_index": 0, "length": seconds * 24},
                },
                "trim_audio": {
                    "class_type": "TrimAudioDuration",
                    "inputs": {"audio": ["23", 0], "start_index": 0.0, "duration": float(seconds)},
                },
            }
        )
        graph["104"]["inputs"]["first_frame"] = ["resize", 0]
        graph["91"]["inputs"].update(images=["trim_frames", 0], audio=["trim_audio", 0])
        graph["92"]["inputs"].update(format="mp4", codec={"codec": "h264"})
        return graph

    def _head_swap(self, details, seed, target, reference, info, prefix):
        if (
            not isinstance(info, VideoInfo)
            or any(type(n) is not int or n <= 0 or n % 32 for n in (info.width, info.height))
            or max(info.width, info.height) > 1024
            or not 48 <= info.frame_count <= 192
            or info.sample_frames != info.frame_count + (5 - info.frame_count % 17) % 17
            or abs(info.duration - info.frame_count / 24) > 1e-6
        ):
            raise ValueError("视频尚未完成归一化")
        template = (self.repo_root / "configs/workflows/h3_head_swap_prompt.txt").read_text()
        description = (
            f"Facial details of <Subject 1>:\n{details.strip()}\n" if details.strip() else ""
        )
        prompt = template.replace("{reference_details}", description)
        graph = HeadSwapWorkflow(
            target,
            reference,
            prompt,
            width=info.width,
            height=info.height,
            seconds=info.frame_count / 24,
            seed=seed,
            turbo=None,
            filename_prefix=prefix,
        ).build()
        graph["trim_frames"] = {
            "class_type": "ImageFromBatch",
            "inputs": {"image": ["10", 0], "batch_index": 0, "length": info.frame_count},
        }
        graph["91"]["inputs"]["images"] = ["trim_frames", 0]
        if not info.has_audio:
            del graph["91"]["inputs"]["audio"]
        graph["92"]["inputs"].update(format="mp4", codec={"codec": "h264"})
        return graph

    def _qwen(
        self, prompt: str, seed: int, target: str, reference: str, fast: bool, prefix: str
    ) -> dict:
        ui = json.loads((self.repo_root / "configs/workflows/qwen_bfs_head_swap.json").read_text())
        values = {str(node["id"]): node["widgets_values"] for node in ui["nodes"]}
        positive = values["30"][0] + ("\n" + prompt if prompt else "")
        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": target}},
            "2": {"class_type": "LoadImage", "inputs": {"image": reference}},
            "10": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": values["10"][0], "weight_dtype": values["10"][1]},
            },
            "11": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": values["11"][0],
                    "type": values["11"][1],
                    "device": values["11"][2],
                },
            },
            "12": {"class_type": "VAELoader", "inputs": {"vae_name": values["12"][0]}},
            "13": {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": ["10", 0],
                    "lora_name": values["13"][0],
                    "strength_model": values["13"][1],
                },
            },
            "14": {
                "class_type": "ModelSamplingAuraFlow",
                "inputs": {"model": ["13", 0], "shift": values["14"][0]},
            },
            "15": {
                "class_type": "CFGNorm",
                "inputs": {
                    "model": ["14", 0],
                    "strength": values["15"][0],
                    "pre_cfg": values["15"][1],
                },
            },
            "30": {
                "class_type": "TextEncodeQwenImageEditPlus",
                "inputs": {
                    "clip": ["11", 0],
                    "vae": ["12", 0],
                    "image1": ["1", 0],
                    "image2": ["2", 0],
                    "prompt": positive,
                },
            },
            "31": {
                "class_type": "TextEncodeQwenImageEditPlus",
                "inputs": {
                    "clip": ["11", 0],
                    "vae": ["12", 0],
                    "image1": ["1", 0],
                    "image2": ["2", 0],
                    "prompt": values["31"][0],
                },
            },
            "32": {
                "class_type": "FluxKontextMultiReferenceLatentMethod",
                "inputs": {"conditioning": ["30", 0], "reference_latents_method": values["32"][0]},
            },
            "33": {
                "class_type": "FluxKontextMultiReferenceLatentMethod",
                "inputs": {"conditioning": ["31", 0], "reference_latents_method": values["33"][0]},
            },
            "34": {"class_type": "VAEEncode", "inputs": {"pixels": ["1", 0], "vae": ["12", 0]}},
            "40": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["16" if fast else "15", 0],
                    "positive": ["32", 0],
                    "negative": ["33", 0],
                    "latent_image": ["34", 0],
                    "seed": seed,
                    "steps": values["23" if fast else "22"][0],
                    "cfg": values["26" if fast else "25"][0],
                    "sampler_name": values["40"][4],
                    "scheduler": values["40"][5],
                    "denoise": values["40"][6],
                },
            },
            "41": {"class_type": "VAEDecode", "inputs": {"samples": ["40", 0], "vae": ["12", 0]}},
            "43": {
                "class_type": "SaveImage",
                "inputs": {"images": ["41", 0], "filename_prefix": prefix},
            },
        }
        if fast:
            graph["16"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": ["15", 0],
                    "lora_name": values["16"][0],
                    "strength_model": values["16"][1],
                },
            }
        return graph
