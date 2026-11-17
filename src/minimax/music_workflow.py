"""ACE-Step XL-SFT 原生工作流；歌曲参数与视频、语音参数独立。"""


class MusicWorkflow:
    MODEL = "acestep_v1.5_xl_sft_bf16.safetensors"
    TEXT = "qwen_0.6b_ace15.safetensors"
    LM = "qwen_4b_ace15.safetensors"
    VAE = "ace_1.5_vae.safetensors"
    NODES = {
        "UNETLoader",
        "DualCLIPLoader",
        "VAELoader",
        "TextEncodeAceStepAudio1.5",
        "EmptyAceStep1.5LatentAudio",
        "ConditioningZeroOut",
        "ModelSamplingAuraFlow",
        "KSampler",
        "VAEDecodeAudio",
        "MinimaxSaveAudio",
    }
    LANGUAGES = {"zh", "en", "yue", "ja", "ko", "unknown"}
    KEYS = {
        f"{note} {quality}"
        for note in (
            "C",
            "C#",
            "Db",
            "D",
            "D#",
            "Eb",
            "E",
            "F",
            "F#",
            "Gb",
            "G",
            "G#",
            "Ab",
            "A",
            "A#",
            "Bb",
            "B",
        )
        for quality in ("major", "minor")
    }

    @classmethod
    def options(cls, payload):
        values = {
            "music_mode": payload.get("music_mode", "song"),
            "music_seconds": payload.get("music_seconds", 60),
            "lyrics": payload.get("lyrics", ""),
            "bpm": payload.get("bpm", 120),
            "music_language": payload.get("music_language", "zh"),
            "music_key": payload.get("music_key", "C major"),
            "music_timesignature": payload.get("music_timesignature", "4"),
        }
        prompt = payload.get("prompt", "")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
            raise ValueError("请填写2000字以内的音乐风格描述")
        if values["music_mode"] not in ("song", "instrumental"):
            raise ValueError("请选择歌曲或纯音乐")
        if type(values["music_seconds"]) is not int or not 30 <= values["music_seconds"] <= 180:
            raise ValueError("音乐时长必须为30至180秒的整数")
        if type(values["bpm"]) is not int or not 10 <= values["bpm"] <= 300:
            raise ValueError("BPM必须为10至300的整数")
        for key, choices in (
            ("music_language", cls.LANGUAGES),
            ("music_key", cls.KEYS),
            ("music_timesignature", {"2", "3", "4", "6"}),
        ):
            if not isinstance(values[key], str) or values[key] not in choices:
                raise ValueError("音乐语言、调性或拍号无效")
        lyrics = values["lyrics"]
        if not isinstance(lyrics, str) or len(lyrics) > 6000:
            raise ValueError("歌词必须为6000字以内的文本")
        if values["music_mode"] == "song" and not lyrics.strip():
            raise ValueError("请填写歌词，或切换为纯音乐")
        values["lyrics"] = lyrics.strip() if values["music_mode"] == "song" else ""
        return values

    def build(self, *, prompt, seed, prefix, **kwargs):
        from minimax.mobile_workflows import MobileWorkflows

        values = self.options({"prompt": prompt, **kwargs})
        MobileWorkflows._validate_path(prefix)
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("音乐seed必须为0至4294967295的整数")
        instrumental = values["music_mode"] == "instrumental"
        return {
            "model": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.MODEL, "weight_dtype": "default"},
            },
            "text": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": self.TEXT,
                    "clip_name2": self.LM,
                    "type": "ace",
                    "device": "default",
                },
            },
            "vae": {"class_type": "VAELoader", "inputs": {"vae_name": self.VAE}},
            "encode": {
                "class_type": "TextEncodeAceStepAudio1.5",
                "inputs": {
                    "clip": ["text", 0],
                    "tags": prompt.strip(),
                    "lyrics": "[Instrumental]" if instrumental else values["lyrics"],
                    "seed": seed,
                    "bpm": values["bpm"],
                    "duration": values["music_seconds"],
                    "timesignature": values["music_timesignature"],
                    "language": "unknown" if instrumental else values["music_language"],
                    "keyscale": values["music_key"],
                    "generate_audio_codes": True,
                    "cfg_scale": 2.0,
                    "temperature": 0.85,
                    "top_p": 1.0,
                    "top_k": 0,
                    "min_p": 0.0,
                },
            },
            "negative": {
                "class_type": "ConditioningZeroOut",
                "inputs": {"conditioning": ["encode", 0]},
            },
            "latent": {
                "class_type": "EmptyAceStep1.5LatentAudio",
                "inputs": {"seconds": values["music_seconds"], "batch_size": 1},
            },
            "schedule": {
                "class_type": "ModelSamplingAuraFlow",
                "inputs": {"model": ["model", 0], "shift": 3.0},
            },
            "sample": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["schedule", 0],
                    "positive": ["encode", 0],
                    "negative": ["negative", 0],
                    "latent_image": ["latent", 0],
                    "seed": seed,
                    "steps": 50,
                    "cfg": 7.0,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "decode": {
                "class_type": "VAEDecodeAudio",
                "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]},
            },
            "save": {
                "class_type": "MinimaxSaveAudio",
                "inputs": {"audio": ["decode", 0], "filename_prefix": prefix},
            },
        }


def music_capabilities(load_info):
    result = {
        "model": "ACE-Step 1.5 XL-SFT",
        "precision": "BF16",
        "available": False,
        "reason": None,
    }
    try:
        info = load_info()
        if not isinstance(info, dict) or MusicWorkflow.NODES - info.keys():
            raise ValueError("音乐生成所需节点尚未就绪")
        for node, field, names in (
            ("UNETLoader", "unet_name", (MusicWorkflow.MODEL,)),
            ("DualCLIPLoader", "clip_name1", (MusicWorkflow.TEXT, MusicWorkflow.LM)),
            ("DualCLIPLoader", "type", ("ace",)),
            ("VAELoader", "vae_name", (MusicWorkflow.VAE,)),
        ):
            choices = info[node]["input"]["required"][field][0]
            if not isinstance(choices, list) or any(name not in choices for name in names):
                raise ValueError("音乐模型权重尚未准备，或ComfyUI未读取音乐模型路径")
        result["available"] = True
    except (ValueError, KeyError, IndexError, TypeError, OSError) as error:
        result["reason"] = (
            str(error) if isinstance(error, ValueError) else "暂时无法确认音乐模型，请稍后重试"
        )
    return result
