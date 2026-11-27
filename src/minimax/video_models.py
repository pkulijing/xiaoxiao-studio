"""网站视频模型契约；复用 ComfyUI 原生 H3 与官方 Flash 节点。"""

import math

from minimax.h3_workflow import H3TextToVideo

VIDEO_MODELS = {
    "h3": {
        "label": "MiniMax H3 INT8",
        "filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "family": "h3",
    },
    "sulphur3_int8": {
        "label": "Sulphur-3 INT8（RL版）",
        "filename": "sulphur3-int8-convrot.safetensors",
        "family": "h3",
    },
    "flash_int8": {
        "label": "HyperFlow Flash INT8（实验）",
        "filename": "minimax_h3_fl2va_hyperflow_flash_14b-int8_convrot.safetensors",
        "family": "flash",
    },
    "flash_q8": {
        "label": "HyperFlow Flash Q8_0（实验）",
        "filename": "minimax_h3_fl2va_hyperflow_flash_14b-Q8_0.gguf",
        "family": "flash",
    },
    "flash_q4": {
        "label": "HyperFlow Flash Q4_K_M（实验）",
        "filename": "minimax_h3_fl2va_hyperflow_flash_14b-Q4_K_M.gguf",
        "family": "flash",
    },
}


def video_options(workflow, *, video_model="h3", video_steps=None, seconds=5):
    if not isinstance(video_model, str) or video_model not in VIDEO_MODELS:
        raise ValueError("请选择支持的视频模型")
    if workflow not in {"i2v", "long_video"}:
        if video_model != "h3" or video_steps is not None:
            raise ValueError("视频模型与步数仅用于图生视频或分段长视频")
        return video_model, 20
    flash = VIDEO_MODELS[video_model]["family"] == "flash"
    if workflow == "long_video" and flash:
        raise ValueError("分段长视频请选择 H3 或 Sulphur-3")
    steps = (6 if flash else 20) if video_steps is None else video_steps
    if type(steps) is not int or steps not in ((4, 6, 8) if flash else (20,)):
        raise ValueError("H3 固定20步，Flash 请选择4、6或8步")
    if workflow == "long_video":
        # 分段时长由 LongVideo.validate 逐段验证，不以请求默认 seconds 限制总长。
        return video_model, steps
    minimum = 5 if flash else 2
    if type(seconds) is not int or not minimum <= seconds <= 8:
        raise ValueError(f"该视频模型支持 {minimum} 至 8 秒的整数时长")
    return video_model, steps


def _filenames(info, node, field):
    try:
        names = info[node]["input"]["required"][field][0]
        return names if isinstance(names, list) else []
    except (KeyError, TypeError, IndexError):
        return []


def video_capabilities(info):
    """只根据运行中 ComfyUI 的节点与文件枚举判断就绪，不触发权重加载。"""
    rows = []
    info = info if isinstance(info, dict) else {}
    names = _filenames(info, "HyperFlowLoader", "unet_name")
    for identifier, spec in VIDEO_MODELS.items():
        reason = None
        if identifier == "sulphur3_int8":
            required = {
                "UNETLoader",
                "CLIPLoader",
                "VAELoader",
                "MiniMaxH3ImageToVideo",
                "MiniMaxH3AddGuide",
                "RandomNoise",
                "KSamplerSelect",
                "BasicScheduler",
                "BasicGuider",
                "SamplerCustomAdvanced",
                "VAEDecode",
                "VAEDecodeAudio",
                "CreateVideo",
                "SaveVideo",
                "LoadImage",
                "ImageScale",
                "ImageFromBatch",
                "TrimAudioDuration",
                "SaveImage",
            }
            if not required <= info.keys():
                reason = "ComfyUI 缺少 Sulphur-3 所需的 H3 视频节点"
            elif spec["filename"] not in _filenames(info, "UNETLoader", "unet_name"):
                reason = "Sulphur-3 权重尚未下载校验完成或未被 ComfyUI 识别"
            elif H3TextToVideo.clip_name not in _filenames(info, "CLIPLoader", "clip_name") or not {
                H3TextToVideo.video_vae,
                H3TextToVideo.audio_vae,
            } <= set(_filenames(info, "VAELoader", "vae_name")):
                reason = "H3 文本编码器或音视频 VAE 尚未就绪"
        elif spec["family"] == "flash":
            if not {"HyperFlowLoader", "HyperFlowSigmas"} <= info.keys():
                reason = "HyperFlow 节点尚未加载；请等待安装并重启后再试"
            elif identifier in {"flash_q8", "flash_q4"} and "UnetLoaderGGUF" not in info:
                reason = "ComfyUI-GGUF 节点尚未加载"
            elif spec["filename"] not in names:
                reason = "该权重尚未下载校验完成或未被 ComfyUI 识别"
        rows.append(
            {
                "id": identifier,
                "label": spec["label"],
                "available": reason is None,
                "reason": reason,
            }
        )
    return {"models": rows}


def execution_metrics(record):
    """ComfyUI历史时间戳包含加载、执行与保存，不包含排队；不冒充纯采样计时。"""
    status = record.get("status")
    if not isinstance(status, dict) or not isinstance(status.get("messages", []), list):
        return {}
    messages = status.get("messages", [])
    times, result = {}, {}
    for message in messages:
        if not isinstance(message, (tuple, list)) or len(message) != 2:
            continue
        event, data = message
        if not isinstance(data, dict):
            continue
        if event in {"execution_start", "execution_success"}:
            value = data.get("timestamp")
            if type(value) in (int, float) and math.isfinite(value):
                times[event] = value
        if event == "execution_cached" and isinstance(data.get("nodes"), list):
            result["video_sampling_cached"] = "14" in data["nodes"]
    if times.keys() >= {"execution_start", "execution_success"}:
        elapsed = (times["execution_success"] - times["execution_start"]) / 1000
        if elapsed >= 0:
            result["video_execution_seconds"] = elapsed
    return result
