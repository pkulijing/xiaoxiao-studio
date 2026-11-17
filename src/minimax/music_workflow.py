"""原生音乐工作流；保留各模型真实输入、精度和生成时长。"""

MUSIC_MODELS = {
    "ace": {"label": "ACE-Step 1.5 XL-SFT", "precision": "BF16", "sample_rate": 48000},
    # 以本次官方vocoder/config.json为准；介绍页的32kHz不适用于这组权重。
    "minimax3": {"label": "MiniMax Music 3", "precision": "INT8", "sample_rate": 44100},
    "yue2": {"label": "YuE2-3B", "precision": "INT8", "sample_rate": 48000},
    "heartmula3": {
        "label": "HeartMuLa 3B · happy-new-year",
        "precision": "BF16 / codec FP32",
        "sample_rate": 48000,
    },
}
DEFAULT_MUSIC_ENGINE = "heartmula3"
ACTIVE_MUSIC_ENGINES = ("heartmula3", "yue2", "minimax3")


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
            "music_engine": payload.get("music_engine", DEFAULT_MUSIC_ENGINE),
            "music_mode": payload.get("music_mode", "song"),
            "music_seconds": payload.get("music_seconds", 60),
            "lyrics": payload.get("lyrics", ""),
            "bpm": payload.get("bpm", 120),
            "music_language": payload.get("music_language", "zh"),
            "music_key": payload.get("music_key", "C major"),
            "music_timesignature": payload.get("music_timesignature", "4"),
        }
        prompt = payload.get("prompt", "")
        if values["music_engine"] == "ace":
            raise ValueError("ACE-Step已停用，请改选HeartMuLa、YuE2或研究备选MiniMax Music 3")
        if (
            not isinstance(values["music_engine"], str)
            or values["music_engine"] not in MUSIC_MODELS
        ):
            raise ValueError("请选择支持的音乐模型")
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
        if values["music_engine"] != "ace":
            return self._other_graph(prompt, seed, prefix, values)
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

    def _other_graph(self, prompt, seed, prefix, values):
        engine = values["music_engine"]
        lyrics = "[Instrumental]" if values["music_mode"] == "instrumental" else values["lyrics"]
        save = {
            "class_type": "MinimaxSaveAudio",
            "inputs": {"audio": ["decode", 0], "filename_prefix": prefix},
        }
        if engine == "heartmula3":
            return {
                "audio": {
                    "class_type": "MinimaxHeartMuLa",
                    "inputs": {
                        "caption": prompt.strip(),
                        "lyrics": lyrics,
                        "seconds": values["music_seconds"],
                        "seed": seed,
                        "ready": "verified",
                    },
                },
                "save": {**save, "inputs": {"audio": ["audio", 0], "filename_prefix": prefix}},
            }
        if engine == "minimax3":
            graph = {
                "model": {
                    "class_type": "UNETLoader",
                    "inputs": {
                        "unet_name": "minimax_music3_dit_int8_convrot.safetensors",
                        "weight_dtype": "default",
                    },
                },
                "text": {
                    "class_type": "CLIPLoader",
                    "inputs": {
                        "clip_name": "minimax_music3_text_encoder_pruned_int8_convrot.safetensors",
                        "type": "minimax",
                        "device": "default",
                    },
                },
                "vae": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": "minimax_music3_dav.safetensors"},
                },
                "encode": {
                    "class_type": "MiniMaxMusic3TextEncode",
                    "inputs": {
                        "clip": ["text", 0],
                        "caption": prompt.strip(),
                        "lyrics": lyrics,
                        "seed": seed,
                        "max_duration": values["music_seconds"],
                        "cfg_scale": 1.7,
                        "top_k": 50,
                    },
                },
                "latent": {
                    "class_type": "EmptyMiniMaxMusic3LatentAudio",
                    "inputs": {"seconds": ["encode", 1], "batch_size": 1},
                },
            }
            model, vae, steps, cfg, sampler, scheduler = (
                ["model", 0],
                ["vae", 0],
                30,
                1.7,
                "euler",
                "simple",
            )
        else:
            graph = {
                "checkpoint": {
                    "class_type": "CheckpointLoaderSimple",
                    "inputs": {"ckpt_name": "yue2_3b_int8_convrot.safetensors"},
                },
                "abc": {
                    "class_type": "YuE2GenerateABC",
                    "inputs": {
                        "clip": ["checkpoint", 1],
                        "style": prompt.strip(),
                        "lyrics": lyrics,
                        "seed": seed,
                        "mode": "full",
                        "max_abc_tokens": 8192,
                        "temperature": 0.7,
                        "top_p": 0.9,
                        "top_k": 30,
                        "repetition_penalty": 1.005,
                        "penalty_window": 100,
                    },
                },
                "encode": {
                    "class_type": "YuE2GenerateMusic",
                    "inputs": {
                        "clip": ["checkpoint", 1],
                        "style": prompt.strip(),
                        "lyrics": lyrics,
                        "abc": ["abc", 0],
                        "seed": seed,
                        "mode": "full",
                        "max_duration": values["music_seconds"],
                        "temperature": 1.0,
                        "top_p": 0.95,
                        "top_k": 100,
                        "repetition_penalty": 1.2,
                        "cfg_scale": 1.0,
                    },
                },
                "latent": {
                    "class_type": "EmptyYuE2LatentAudio",
                    "inputs": {"seconds": ["encode", 1], "batch_size": 1},
                },
            }
            model, vae, steps, cfg, sampler, scheduler = (
                ["checkpoint", 0],
                ["checkpoint", 2],
                32,
                1.0,
                "dpm_2",
                "sgm_uniform",
            )
        graph.update(
            {
                "negative": {
                    "class_type": "ConditioningZeroOut",
                    "inputs": {"conditioning": ["encode", 0]},
                },
                "sample": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": model,
                        "positive": ["encode", 0],
                        "negative": ["negative", 0],
                        "latent_image": ["latent", 0],
                        "seed": seed,
                        "steps": steps,
                        "cfg": cfg,
                        "sampler_name": sampler,
                        "scheduler": scheduler,
                        "denoise": 1.0,
                    },
                },
                "decode": {
                    "class_type": "VAEDecodeAudio",
                    "inputs": {"samples": ["sample", 0], "vae": vae},
                },
                "save": save,
            }
        )
        return graph


def music_capabilities(load_info):
    reason = "模型运行环境或权重尚未准备"
    try:
        info = load_info()
        if not isinstance(info, dict):
            info = {}
    except (ValueError, KeyError, IndexError, TypeError, OSError) as error:
        info = {}
        reason = str(error) if isinstance(error, ValueError) else "暂时无法确认音乐模型，请稍后重试"

    def visible(node, field, name):
        try:
            return name in info[node]["input"]["required"][field][0]
        except (KeyError, TypeError, IndexError):
            return False

    models = []
    for engine in ACTIVE_MUSIC_ENGINES:
        fixture = MusicWorkflow().build(
            music_engine=engine, prompt="test", lyrics="test", seed=0, prefix="safe/result"
        )
        available = all(n["class_type"] in info for n in fixture.values())
        for node in fixture.values():
            for field in ("unet_name", "clip_name", "vae_name", "ckpt_name", "type", "ready"):
                if field in node["inputs"]:
                    available = available and visible(
                        node["class_type"], field, node["inputs"][field]
                    )
        tier = (
            "default"
            if engine == DEFAULT_MUSIC_ENGINE
            else ("research" if engine == "minimax3" else "alternative")
        )
        models.append(
            {
                "id": engine,
                **MUSIC_MODELS[engine],
                "tier": tier,
                "available": available,
                "reason": None if available else reason,
            }
        )
    default = next(item for item in models if item["id"] == DEFAULT_MUSIC_ENGINE)
    return {
        "model": default["label"],
        "precision": default["precision"],
        "available": default["available"],
        "reason": default["reason"],
        "default_model": DEFAULT_MUSIC_ENGINE,
        "models": models,
    }
