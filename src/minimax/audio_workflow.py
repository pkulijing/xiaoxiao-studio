"""纯音频工作流及网页可用能力，模型依赖由独立运行环境持有。"""

import json
from pathlib import Path

from minimax.orpheus import MAX_TEXT, installed, model_paths
from minimax.repo_paths import main_checkout

TTS_MAX_SECONDS = 3600

MODEL_CAPABILITIES = [
    {
        "id": "ming3",
        "label": "Ming 3.0 · 0.5B",
        "workflow": "tts",
        "capabilities": {
            "voice_design": True,
            "reference_audio": True,
            "reference_audio_optional": True,
            "reference_text": True,
            "instruct": True,
            "languages": ["Chinese", "English"],
        },
    },
    {
        "id": "breeze2",
        "label": "Breeze TTS 2",
        "workflow": "tts",
        "capabilities": {
            "voice_design": True,
            "reference_audio": True,
            "reference_audio_optional": True,
            "reference_text": True,
            "instruct": True,
            "languages": ["Chinese", "English"],
        },
    },
    {
        "id": "voxcpm2",
        "label": "VoxCPM2 · 2B",
        "workflow": "tts",
        "capabilities": {
            "voice_design": True,
            "reference_audio": True,
            "reference_audio_optional": True,
            "reference_text": True,
            "reference_text_optional": True,
            "instruct": True,
        },
    },
    {
        "id": "morpheus",
        "label": "mOrpheus · 3B",
        "workflow": "tts",
        "capabilities": {"languages": ["English"], "voices": ["baddy"], "max_text": MAX_TEXT},
    },
    {
        "id": "meanvc2",
        "label": "MeanVC 2",
        "workflow": "voice_convert",
        "capabilities": {"reference_audio": True},
    },
]


def runtime_file(repo_root: Path) -> Path:
    try:
        root = main_checkout(repo_root)
    except RuntimeError:
        root = repo_root
    return root / "third_party/audio/runtime.json"


def audio_models(repo_root: Path) -> list[dict]:
    try:
        runtime = json.loads(runtime_file(repo_root).read_text())
    except (OSError, ValueError):
        runtime = {}
    models = []
    for spec in MODEL_CAPABILITIES:
        item = runtime.get(spec["id"], {})
        available = (
            bool(item.get("ready"))
            and all(
                isinstance(item.get(key), str) and Path(item[key]).is_file()
                for key in ("python", "worker")
            )
            and Path(item.get("model_root", "__missing__")).is_dir()
        )
        if spec["id"] == "morpheus":
            available = installed(repo_root)
        models.append(
            {
                **spec,
                "available": available,
                "reason": None if available else "模型尚未准备或验证完成",
            }
        )
    return models


class AudioWorkflow:
    def __init__(self, repo_root: Path):
        self.repo_root = repo_root

    def build(
        self,
        workflow,
        *,
        prompt="",
        audio_model="ming3",
        language="Chinese",
        voice="",
        instruct="",
        reference_text="",
        conversion_mode="preserve",
        target=None,
        reference=None,
        seed=42,
        prefix,
    ):
        # 复用项目路径契约，避免模型或用户文本成为文件系统路径。
        from minimax.mobile_workflows import MobileWorkflows

        MobileWorkflows._validate_path(prefix)
        spec = next((item for item in MODEL_CAPABILITIES if item["id"] == audio_model), None)
        if spec is None or workflow != spec["workflow"]:
            raise ValueError("请选择当前操作支持的语音模型")
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("语音 seed 必须为 0 至 2^32-1 的整数")
        if any(not isinstance(value, str) for value in (prompt, voice, instruct, reference_text)):
            raise ValueError("语音文本参数必须是字符串")
        if len(prompt) > 8000 or len(instruct) > 1000 or len(reference_text) > 2000:
            raise ValueError("语音文本过长，请拆成短段")
        if conversion_mode != "preserve":
            raise ValueError("当前换声只提供保留源表演的声音转换")
        if audio_model == "morpheus":
            if not prompt.strip() or len(prompt) > MAX_TEXT:
                raise ValueError(f"mOrpheus 台词须为 1–{MAX_TEXT} 字符")
            if language != "English" or voice not in {"", "baddy"}:
                raise ValueError("mOrpheus 仅支持英语和 baddy 音色")
            if reference or target or instruct or reference_text:
                raise ValueError("mOrpheus 不支持参考音克隆或声音描述，请直接在台词中使用情绪标签")
            model, codec = model_paths(self.repo_root)
            return {
                "model": {
                    "class_type": "OrpheusModelLoader",
                    "inputs": {"snac_model_path": str(codec), "orpheus_model_path": str(model)},
                },
                "audio": {
                    "class_type": "OrpheusGenerate",
                    "inputs": {
                        "model": ["model", 0],
                        "text": prompt.strip(),
                        "voice": "baddy",
                        "element": "none",
                        "element_position": "none",
                        "temperature": 0.6,
                        "top_p": 0.95,
                        "repetition_penalty": 1.1,
                        "max_new_tokens": 2700,
                        "seed": seed,
                    },
                },
                "save": {
                    "class_type": "MinimaxSaveAudio",
                    "inputs": {"audio": ["audio", 0], "filename_prefix": prefix},
                },
            }
        if voice:
            raise ValueError("当前模型请通过音色描述或参考音频指定声音")
        graph = {}
        inputs = {
            "audio_model": audio_model,
            "text": prompt.strip(),
            "language": language,
            "instruct": instruct.strip(),
            "reference_text": reference_text.strip(),
            "seed": seed,
        }
        if workflow == "tts":
            if not prompt.strip():
                raise ValueError("请填写要朗读的台词")
            supported_languages = spec["capabilities"].get("languages")
            if supported_languages and language not in supported_languages:
                raise ValueError("本轮语音生成仅提供中文或英语")
            if (
                reference
                and not reference_text.strip()
                and not spec["capabilities"].get("reference_text_optional")
            ):
                raise ValueError("参考音频需要对应的准确文字稿")
            if not reference and not instruct.strip():
                raise ValueError("请填写音色描述或选择参考音频")
        else:
            if not target or not reference:
                raise ValueError("换声需要源音频和目标参考音频")
        for name, path in (("source", target), ("reference", reference)):
            if path:
                MobileWorkflows._validate_image_path(path)
                graph[name] = {"class_type": "LoadAudio", "inputs": {"audio": path}}
                inputs[name] = [name, 0]
        graph["audio"] = {"class_type": "MinimaxSpeech", "inputs": inputs}
        graph["save"] = {
            "class_type": "MinimaxSaveAudio",
            "inputs": {"audio": ["audio", 0], "filename_prefix": prefix},
        }
        return graph
