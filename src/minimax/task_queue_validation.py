"""在登记等待任务前完成校验，不申请或释放 GPU 资源。"""

import math
import secrets
from copy import deepcopy

from PIL import Image

from minimax.audio_media import AudioMedia
from minimax.audio_workflow import MODEL_CAPABILITIES as AUDIO_MODEL_CAPABILITIES
from minimax.h3_talking_media import H3TalkingMedia
from minimax.h3_talking_workflow import H3_TALKING_MAX_SECONDS, H3TalkingWorkflow
from minimax.head_swap_media import VideoInfo
from minimax.lip_sync_geometry import LipSyncGeometry
from minimax.music_workflow import MusicWorkflow
from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia
from minimax.video_models import video_options


class TaskQueueValidation:
    WORKFLOWS = frozenset(
        {
            "moss",
            "h3_image",
            "z_image",
            "sensenova",
            "qwen",
            "i2i",
            "i2v",
            "video_head_swap",
            "video_motion_transfer",
            "tts",
            "voice_convert",
            "long_video",
            "lip_sync",
            "music",
        }
    )

    def __init__(self, service):
        self.service = service

    def validate(self, payload) -> tuple[dict, list[str]]:
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("workflow"), str)
            or payload["workflow"] not in self.WORKFLOWS
        ):
            raise ValueError("不支持的等待任务类型")
        payload = deepcopy(payload)
        workflow = payload["workflow"]
        if workflow in {"tts", "voice_convert"}:
            from minimax.speech_delivery import speech_format

            payload["audio_format"] = speech_format(payload.get("audio_format", "wav"))
        seed = payload.get("seed")
        if seed is None:
            seed = secrets.randbelow(2**32)
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("seed 必须在 0 到 4294967295 之间")
        payload["seed"] = seed
        service = self.service
        model, steps = video_options(
            workflow,
            video_model=payload.get("video_model", "h3"),
            video_steps=payload.get("video_steps"),
            seconds=payload.get("seconds", 5),
        )
        if model != "h3":
            service.require_video_model(model)
        if workflow in {"i2v", "long_video"}:
            payload.update(video_model=model, video_steps=steps)
        edit_model = payload.get("edit_model", "qwen")
        edit_task = payload.get("edit_task", "edit")
        service.workflows.validate_edit_model(workflow, edit_model)
        service.workflows.validate_edit_task(
            workflow, edit_task, payload.get("prompt", ""), payload.get("reference_id")
        )
        service.workflows.validate_self_correction(
            workflow, edit_model, payload.get("self_correction", False)
        )
        service.validate_gpu_task(payload)
        payload["prompt"] = "" if workflow == "long_video" else payload.get("prompt", "").strip()
        protected = []
        paths, rows = {}, {}

        def read(role, media):
            identifier = payload.get(role)
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("必要输入素材缺失")
            row = service._file(identifier)
            if row["kind"] not in {"input", "output"} or (
                not row["media_type"].startswith("audio/")
                if media == "audio"
                else row["media_type"] != media
            ):
                raise ValueError(
                    "动作视频请选择视频，角色图片请选择图片"
                    if workflow == "video_motion_transfer"
                    else "原片请选择视频，参考人像请选择图片"
                    if workflow == "video_head_swap"
                    else "请选择音频输入"
                    if media == "audio"
                    else "请选择正确类型的输入素材"
                )
            path = service.file_path(identifier)
            if media == "image/png":
                try:
                    with Image.open(path) as image:
                        image.verify()
                except (OSError, ValueError) as error:
                    raise ValueError("输入图片无法读取") from error
            rows[role] = row
            paths[role] = (
                "minimax-mobile/" + row["path"] + (" [output]" if row["kind"] == "output" else "")
            )
            if identifier not in protected:
                protected.append(identifier)
            return path

        if payload.get("comparison_case"):
            from minimax.music_comparison import MusicComparison

            protected.append(MusicComparison(service).validate(payload))
        image_roles = {
            "qwen": ("target_id", "reference_id"),
            "i2i": ("target_id",),
            "i2v": ("target_id",),
            "long_video": ("target_id",),
            "lip_sync": ("target_id",),
            "video_head_swap": ("reference_id",),
            "video_motion_transfer": ("reference_id",),
        }.get(workflow, ())
        if workflow == "i2i" and payload.get("reference_id") is not None:
            image_roles += ("reference_id",)
        for role in image_roles:
            read(role, "image/png")
        if workflow == "video_head_swap":
            source = read("target_id", "video/mp4")
            info = SegmentedHeadSwapMedia.inspect(source)
            first = SegmentedHeadSwapMedia.plan(info)[0]
            scale = min(1.0, 1024 / max(info.width, info.height))
            width, height = (
                max(32, math.ceil(side * scale / 32) * 32) for side in (info.width, info.height)
            )
            frames = first["frames"]
            self._build(
                payload,
                paths,
                rows,
                video_info=VideoInfo(
                    width,
                    height,
                    frames / 24,
                    info.has_audio,
                    frames,
                    frames + (5 - frames % 17) % 17,
                ),
            )
        elif workflow == "video_motion_transfer":
            from minimax.motion_transfer_media import MotionTransferMedia
            from minimax.segmented_motion_transfer_media import SegmentedMotionTransferMedia

            service.require_motion_transfer()
            source = read("target_id", "video/mp4")
            info = SegmentedMotionTransferMedia.inspect(source)
            width, height = MotionTransferMedia.target_size(info.width, info.height)
            plan = SegmentedMotionTransferMedia.plan(info)
            first = plan[0]
            frames = first["frames"]
            is_segmented = len(plan) > 1
            self._build(
                payload,
                paths,
                rows,
                video_info=VideoInfo(
                    width,
                    height,
                    frames / MotionTransferMedia.FPS,
                    False if is_segmented else info.has_audio,
                    frames,
                    MotionTransferMedia.align_frames(frames),
                ),
                tail_prefix=f"minimax-mobile/{payload['id']}/tail_s0_a0" if is_segmented else None,
            )
        elif workflow == "long_video":
            segments, continuity, _ = service.long_video.validate(payload)
            payload["prompt"] = "\n".join(item["prompt"] for item in segments)
            payload.update(
                segments=[
                    {"prompt": item["prompt"], "seconds": item["seconds"]} for item in segments
                ],
                continuity=continuity,
            )
            if model == "h3":
                service.lip_sync.require_model("h3")
            picture = rows["target_id"]
            for segment in segments:
                service.workflows._i2v(
                    segment["prompt"],
                    (seed + segment["index"]) % 2**32,
                    paths["target_id"],
                    (picture["width"], picture["height"]),
                    segment["seconds"],
                    f"minimax-mobile/{payload['id']}/result",
                    video_model=model,
                    video_steps=steps,
                )
        elif workflow == "lip_sync":
            model = payload.get("lip_sync_model") or "soulx"
            if model not in {"soulx", "h3"}:
                raise ValueError("不支持的口播模型")
            payload["lip_sync_model"] = model
            audio = read("reference_id", "audio")
            maximum = H3_TALKING_MAX_SECONDS if model == "h3" else 60
            info = AudioMedia.inspect(audio, max_duration=maximum)
            minimum = 0.3 if model == "h3" else 0
            if (
                not math.isfinite(info.duration)
                or not minimum <= info.duration <= maximum
                or info.duration <= 0
            ):
                raise ValueError(f"语音须为 {minimum}–{maximum} 秒，不会自动截断")
            picture = rows["target_id"]
            geometry = (H3TalkingMedia.geometry if model == "h3" else LipSyncGeometry.from_size)(
                picture["width"], picture["height"]
            )
            service.lip_sync.require_model(model)
            if model == "h3":
                H3TalkingWorkflow(
                    image=paths["target_id"],
                    audio=paths["reference_id"],
                    seed=seed,
                    seconds=info.duration,
                    width=geometry.canvas_size[0],
                    height=geometry.canvas_size[1],
                    filename_prefix=f"minimax-mobile/{payload['id']}/result",
                ).build()
        else:
            if workflow in {"tts", "voice_convert"}:
                payload["audio_model"] = payload.get("audio_model") or (
                    "meanvc2" if workflow == "voice_convert" else "ming3"
                )
                for key, default in (
                    ("language", "Chinese"),
                    ("voice", ""),
                    ("instruct", ""),
                    ("reference_text", ""),
                    ("conversion_mode", "preserve"),
                ):
                    payload.setdefault(key, default)
                roles = (
                    ("target_id", "reference_id")
                    if workflow == "voice_convert"
                    else ("reference_id",)
                )
                for role in roles:
                    if workflow == "tts" and not payload.get(role):
                        continue
                    audio = read(role, "audio")
                    info = AudioMedia.inspect(
                        audio, max_duration=600 if role == "target_id" else 90
                    )
                    if workflow == "voice_convert" and info.duration < 0.5:
                        raise ValueError("声音转换的源录音和目标参考音均须至少 0.5 秒")
                # 转写只使用 CPU；保存实际文字，派发和重启都不再重复转写。
                reference_text = payload.get("reference_text", "")
                if not isinstance(reference_text, str):
                    raise ValueError("语音文本参数必须是字符串")
                spec = next(
                    (
                        item
                        for item in AUDIO_MODEL_CAPABILITIES
                        if item["id"] == payload["audio_model"]
                    ),
                    None,
                )
                ref_text_optional = bool(
                    spec and spec["capabilities"].get("reference_text_optional")
                )
                if (
                    workflow == "tts"
                    and payload.get("reference_id")
                    and not reference_text.strip()
                    and not ref_text_optional
                ):
                    payload["reference_text"] = service.transcript(payload["reference_id"])["text"]
            if workflow == "music":
                payload.update(MusicWorkflow.options(payload))
                capability = service.music_capabilities()
                selected = next(
                    (
                        item
                        for item in capability.get("models", [])
                        if item["id"] == payload["music_engine"]
                    ),
                    capability,
                )
                if not selected.get("available"):
                    raise ValueError(selected.get("reason") or "音乐模型运行环境或权重尚未准备")
            self._build(payload, paths, rows)
        return payload, protected

    def _build(self, payload, paths, rows, **extra):
        workflow = payload["workflow"]
        options = {
            key: payload[key]
            for key in (
                "aspect",
                "fast",
                "self_correction",
                "edit_model",
                "edit_task",
                "seconds",
                "video_model",
                "audio_model",
                "language",
                "voice",
                "instruct",
                "reference_text",
                "conversion_mode",
                "music_mode",
                "music_engine",
                "music_seconds",
                "lyrics",
                "bpm",
                "music_language",
                "music_key",
                "music_timesignature",
            )
            if key in payload
        }
        if workflow == "voice_convert" and not options.get("audio_model"):
            options["audio_model"] = "meanvc2"
        if workflow == "tts" and not options.get("audio_model"):
            options["audio_model"] = "ming3"
        if workflow == "i2v":
            options["video_steps"] = payload["video_steps"]
        for role in ("target", "reference"):
            row = rows.get(role + "_id")
            if row is not None:
                options[role + "_size"] = (row["width"], row["height"])
        self.service.workflows.build(
            workflow,
            prompt=payload["prompt"],
            seed=payload["seed"],
            target=paths.get("target_id"),
            reference=paths.get("reference_id"),
            prefix=f"minimax-mobile/{payload['id']}/result",
            **options,
            **extra,
        )
