"""将已验证的生成参数封装为仅保存最终图片或视频的固定 API 图。"""

import json
import re
from pathlib import Path, PurePosixPath

from minimax.h3_head_swap import HeadSwapWorkflow
from minimax.h3_workflow import H3TextToVideo
from minimax.head_swap_media import VideoInfo
from minimax.image_aspects import IMAGE_ASPECT_SIZES
from minimax.image_editor import ImageEditor
from minimax.video_models import VIDEO_MODELS, video_options


class MobileWorkflows:
    ASPECTS = IMAGE_ASPECT_SIZES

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
        self_correction: bool = False,
        edit_model: str = "qwen",
        edit_task: str = "edit",
        seconds: int = 5,
        video_model: str = "h3",
        video_steps: int | None = None,
        target_size: tuple[int, int] | None = None,
        reference_size: tuple[int, int] | None = None,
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
        continue_motion: str | None = None,
        tail_prefix: str | None = None,
        prefix: str,
    ) -> dict:
        video_model, resolved_steps = video_options(
            workflow, video_model=video_model, video_steps=video_steps, seconds=seconds
        )
        self.validate_edit_model(workflow, edit_model)
        self.validate_self_correction(workflow, edit_model, self_correction)
        self.validate_edit_task(workflow, edit_task, prompt, reference)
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
        if workflow not in {
            "moss",
            "h3_image",
            "z_image",
            "sensenova",
            "qwen",
            "i2i",
            "i2v",
            "video_head_swap",
            "video_motion_transfer",
        }:
            raise ValueError("不支持的工作流")
        if aspect not in self.ASPECTS:
            raise ValueError("请选择支持的画面比例")
        if type(seed) is not int or not 0 <= seed < 2**64:
            raise ValueError("seed 必须为 0 至 2^64-1 的整数")
        if not isinstance(prompt, str):
            raise ValueError("提示词必须为文本")
        if type(fast) is not bool:
            raise ValueError("快速模式必须为布尔值")
        self._validate_path(prefix)
        if workflow == "sensenova":
            from minimax.sensenova_workflow import SenseNovaWorkflow

            width, height = self.ASPECTS[aspect]
            return SenseNovaWorkflow(
                prompt=prompt,
                width=width,
                height=height,
                seed=seed,
                fast=fast,
                self_correction=self_correction,
                filename_prefix=prefix,
            ).build()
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
        if workflow == "video_motion_transfer":
            self._validate_image_path(reference)
            if continue_motion is not None:
                self._validate_image_path(continue_motion)
            if tail_prefix is not None:
                self._validate_path(tail_prefix)
            return self._motion_transfer(
                prompt,
                seed,
                target,
                reference,
                video_info,
                prefix,
                continue_motion=continue_motion,
                tail_prefix=tail_prefix,
            )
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
                if reference is not None:
                    self._validate_image_path(reference)
                return ImageEditor(self.repo_root).build(
                    model=edit_model,
                    image=target,
                    reference=reference,
                    prompt=prompt,
                    target_size=self.ASPECTS[aspect] if edit_task == "identity" else target_size,
                    task=edit_task,
                    input_size=target_size,
                    reference_size=reference_size,
                    seed=seed,
                    fast=fast,
                    self_correction=self_correction,
                    prefix=prefix,
                )
            if type(seconds) is not int or not 2 <= seconds <= 8:
                raise ValueError("视频时长必须为 2 至 8 秒的整数")
            return self._i2v(
                prompt.strip(),
                seed,
                target,
                target_size,
                seconds,
                prefix,
                video_model=video_model,
                video_steps=resolved_steps,
            )
        self._validate_image_path(reference)
        return ImageEditor(self.repo_root).build(
            model=edit_model,
            image=target,
            reference=reference,
            prompt=prompt,
            target_size=target_size or (1024, 1024),
            reference_size=reference_size,
            seed=seed,
            fast=fast,
            prefix=prefix,
            task="head_swap",
        )

    @staticmethod
    def validate_edit_task(workflow, edit_task, prompt, reference):
        if edit_task not in {"edit", "identity"}:
            raise ValueError("不支持的图片编辑任务")
        if edit_task == "identity" and (
            workflow != "i2i"
            or reference is not None
            or not isinstance(prompt, str)
            or not prompt.strip()
        ):
            raise ValueError("身份参考仅支持图片编辑，需要单张人像和新画面描述")

    @staticmethod
    def validate_self_correction(workflow, edit_model, self_correction):
        if type(self_correction) is not bool or (
            self_correction
            and not (workflow == "sensenova" or (workflow == "i2i" and edit_model == "sensenova"))
        ):
            raise ValueError("自修正仅支持 SenseNova 生图和编辑")

    @staticmethod
    def validate_edit_model(workflow: str, edit_model: str) -> None:
        if not isinstance(edit_model, str) or edit_model not in {
            "qwen",
            "moss",
            "h3_image",
            "sensenova",
        }:
            raise ValueError("编辑模型必须选择千问、MOSS、H3-Image 或 SenseNova")
        if edit_model == "sensenova" and workflow != "i2i":
            raise ValueError("SenseNova 仅支持生图与图片编辑")
        if workflow not in {"i2i", "qwen"} and edit_model != "qwen":
            raise ValueError("仅图片编辑和图片换头支持选择编辑模型")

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
        *,
        video_model: str = "h3",
        video_steps: int | None = None,
    ) -> dict:
        # 普通网站时长已由build校验；本辅助图还服务LongVideo既有的10秒分镜。
        video_model, video_steps = video_options(
            "long_video" if seconds == 10 else "i2v",
            video_model=video_model,
            video_steps=video_steps,
            seconds=seconds,
        )
        scale = min(1.0, 1024 / max(target_size))
        # 与上传时的整数像素缩放一致，再按最近 32 倍数对齐，平手向上。
        width, height = (max(32, ((round(side * scale) + 16) // 32) * 32) for side in target_size)
        graph = H3TextToVideo(
            prompt=prompt,
            unet_name=VIDEO_MODELS[video_model]["filename"],
            seed=seed,
            width=width,
            height=height,
            seconds=seconds,
            fps=24,
            steps=20,
            filename_prefix=prefix,
        ).build()
        if VIDEO_MODELS[video_model]["family"] == "flash":
            graph["6"] = {
                "class_type": "HyperFlowLoader",
                "inputs": {"unet_name": VIDEO_MODELS[video_model]["filename"]},
            }
            graph["9"] = {
                "class_type": "HyperFlowSigmas",
                "inputs": {"model": ["6", 0], "steps": video_steps},
            }
            graph["17"]["inputs"]["sampler_name"] = "euler"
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
            or not 1 <= info.frame_count <= 192
            or info.sample_frames
            != max(48, info.frame_count) + (5 - max(48, info.frame_count) % 17) % 17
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
            seconds=max(48, info.frame_count) / 24,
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

    def _motion_transfer(
        self,
        prompt,
        seed,
        target,
        reference,
        info,
        prefix,
        *,
        continue_motion: str | None = None,
        tail_prefix: str | None = None,
    ):
        from minimax.motion_transfer_media import MotionTransferMedia
        from minimax.wan_animate_workflow import WanAnimateWorkflow

        overlap = 1 if continue_motion else 0
        if (
            not isinstance(info, VideoInfo)
            or any(type(n) is not int or n <= 0 or n % 16 for n in (info.width, info.height))
            or info.width * info.height > MotionTransferMedia.MAX_AREA
            or not 1 <= info.frame_count <= MotionTransferMedia.MAX_FRAMES - overlap
            or info.sample_frames != MotionTransferMedia.align_frames(info.frame_count + overlap)
            or abs(info.duration - info.frame_count / MotionTransferMedia.FPS) > 1e-6
        ):
            raise ValueError("动作迁移视频尚未完成归一化")
        return WanAnimateWorkflow(
            video=target,
            reference=reference,
            video_info=info,
            prompt=prompt,
            seed=seed,
            filename_prefix=prefix,
            continue_motion=continue_motion,
            tail_prefix=tail_prefix,
        ).build()
