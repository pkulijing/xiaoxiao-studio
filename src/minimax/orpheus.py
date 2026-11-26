"""mOrpheus 本地资源及 SNAC 音频码契约；不加载 GPU 或访问网络。"""

import hashlib
import json
import re
from pathlib import Path

MODEL_REVISION = "c038a57949437650061fe2b5fee237ccfbdbac2c"
SNAC_REVISION = "d73ad176a12188fcf4f360ba3bf2c2fbbe8f58ec"
NODE_REVISION = "a622c51567492483829ff20ea416c28e599ddc51"
MAX_TEXT = 1000


def model_paths(repo_root):
    from minimax.repo_paths import main_checkout

    try:
        root = main_checkout(repo_root)
    except RuntimeError:
        root = Path(repo_root)
    return root / "models/audio/morpheus", root / "models/audio/snac_24khz"


def local_paths(model_path, snac_path):
    model, snac = Path(model_path), Path(snac_path)
    if not all(path.is_absolute() for path in (model, snac)):
        raise ValueError("Orpheus 仅接受本地绝对路径，不自动下载模型")
    files = [(model, name) for name in ("config.json", "tokenizer.json", "tokenizer_config.json")]
    files += [(snac, name) for name in ("config.json", "pytorch_model.bin")]
    index = model / "model.safetensors.index.json"
    if index.is_file():
        weights = set(json.loads(index.read_text())["weight_map"].values())
        if not weights or any(Path(name).name != name for name in weights):
            raise ValueError("模型权重索引无效")
        files += [(model, name) for name in weights]
    else:
        files.append((model, "model.safetensors"))
    for directory, name in files:
        path = directory / name
        if not path.is_file() or path.stat().st_size == 0:
            raise FileNotFoundError(f"缺少本地模型文件：{path}")
    return model, snac


def decode_codebooks(tokens):
    """Orpheus 每帧七个 token，对应 SNAC 三层 1:2:4 码本。"""
    tokens = list(tokens)
    if 128257 not in tokens:
        raise ValueError("模型没有生成音频开始标记")
    tokens = tokens[tokens.index(128257) + 1 :]
    if 128258 in tokens:
        tokens = tokens[: tokens.index(128258)]
    tokens = tokens[: len(tokens) // 7 * 7]
    if not tokens:
        raise ValueError("模型没有生成完整音频帧")
    layers = [[], [], []]
    for start in range(0, len(tokens), 7):
        frame = [int(tokens[start + i]) - 128266 - i * 4096 for i in range(7)]
        if any(not 0 <= code < 4096 for code in frame):
            raise ValueError("模型生成了无效的 SNAC 音频码")
        layers[0].append(frame[0])
        layers[1].extend((frame[1], frame[4]))
        layers[2].extend((frame[2], frame[3], frame[5], frame[6]))
    return layers


def split_text(text, limit=200):
    chunks, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if current and len(current) + len(sentence) + 1 > limit:
            chunks.append(current)
            current = ""
        while len(sentence) > limit:
            # Prefer whitespace, preserving an expression tag when possible.
            cut = sentence.rfind(" ", 0, limit + 1)
            cut = cut if cut > 0 else limit
            chunks.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


def installed(repo_root):
    model, snac = model_paths(repo_root)
    node = model.parents[2] / "third_party/ComfyUI/custom_nodes/ComfyUI-Orpheus-TTS"
    try:
        config = json.loads((node / ".minimax-local.json").read_text())
        local_paths(str(model), str(snac))
        return (
            config.get("upstream_revision") == NODE_REVISION
            and config.get("model_path") == str(model)
            and config.get("snac_path") == str(snac)
            and hashlib.sha256((node / "_minimax_adapter.py").read_bytes()).hexdigest()
            == config.get("adapter_sha256")
            and hashlib.sha256((node / "_minimax_orpheus.py").read_bytes()).hexdigest()
            == config.get("helper_sha256")
            and "NODE_CLASS_MAPPINGS = adapt_nodes(" in (node / "tts_nodes.py").read_text()
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False
