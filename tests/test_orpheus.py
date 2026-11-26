import json

import pytest

from minimax.orpheus import decode_codebooks, local_paths, split_text


def test_codebooks_follow_independent_snac_frame_layout():
    tokens = [128257, 128276, 132383, 136490, 140597, 144704, 148811, 152918, 128258]
    assert decode_codebooks(tokens) == [[10], [21, 54], [32, 43, 65, 76]]


@pytest.mark.parametrize("tokens", [[], [128258], [128257, 128266], [128257] + [128266] * 7])
def test_missing_or_invalid_codes_raise_instead_of_returning_silence(tokens):
    with pytest.raises(ValueError):
        decode_codebooks(tokens)


def test_partial_last_frame_is_trimmed_and_end_token_stops_parsing():
    frame = [128266 + 4096 * i + i for i in range(7)]
    assert decode_codebooks([128257] + frame + [128266, 128258, 42]) == [[0], [1, 4], [2, 3, 5, 6]]


def test_local_paths_reject_remote_repository_ids(tmp_path):
    with pytest.raises(ValueError, match="本地"):
        local_paths("MrDragonFox/model", str(tmp_path))


def test_local_paths_check_complete_checkpoint_and_tokenizer(tmp_path):
    model, snac = tmp_path / "morpheus", tmp_path / "snac"
    model.mkdir()
    snac.mkdir()
    for directory, files in [
        (model, ["config.json", "tokenizer.json", "tokenizer_config.json"]),
        (snac, ["config.json", "pytorch_model.bin"]),
    ]:
        for name in files:
            (directory / name).write_text("{}")
    (model / "model.safetensors.index.json").write_text(
        json.dumps(
            {
                "weight_map": {
                    "x": "model-00001-of-00002.safetensors",
                    "y": "model-00002-of-00002.safetensors",
                }
            }
        )
    )
    (model / "model-00001-of-00002.safetensors").write_bytes(b"weights")
    with pytest.raises(FileNotFoundError):
        local_paths(str(model), str(snac))
    (model / "model-00002-of-00002.safetensors").write_bytes(b"weights")
    assert local_paths(str(model), str(snac)) == (model, snac)


def test_chunks_cover_long_sentence_and_preserve_tags():
    text = "Hello <chuckle> friend. " + "A" * 470
    chunks = split_text(text, 200)
    assert all(0 < len(chunk) <= 200 for chunk in chunks)
    assert "".join("".join(chunks).split()) == "".join(text.split())
    assert "<chuckle>" in chunks[0]


def test_generation_failure_returns_models_to_cpu_and_propagates(monkeypatch):
    import importlib.util
    import sys
    from contextlib import nullcontext
    from pathlib import Path
    from types import ModuleType, SimpleNamespace

    import minimax.orpheus as orpheus

    monkeypatch.setitem(sys.modules, "configs.comfy_nodes._minimax_orpheus", orpheus)
    module_spec = importlib.util.spec_from_file_location(
        "configs.comfy_nodes.orpheus_local",
        Path(__file__).parents[1] / "configs/comfy_nodes/orpheus_local.py",
    )
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    device = SimpleNamespace(type="cuda", index=0)
    mm = ModuleType("comfy.model_management")
    mm.get_torch_device = lambda: device
    mm.unload_all_models = lambda: None
    mm.soft_empty_cache = lambda: None
    mm.throw_exception_if_processing_interrupted = lambda: None
    comfy = ModuleType("comfy")
    comfy.model_management = mm
    monkeypatch.setitem(sys.modules, "comfy", comfy)
    monkeypatch.setitem(sys.modules, "comfy.model_management", mm)
    torch = ModuleType("torch")
    torch.inference_mode = nullcontext
    torch.random = SimpleNamespace(fork_rng=lambda **kw: nullcontext())
    torch.manual_seed = lambda seed: None
    monkeypatch.setitem(sys.modules, "torch", torch)
    transformers = ModuleType("transformers")
    transformers.StoppingCriteria = object
    transformers.StoppingCriteriaList = list
    monkeypatch.setitem(sys.modules, "transformers", transformers)

    class Base:
        def process_prompt(self, *args):
            return None, None

    class Model:
        def __init__(self):
            self.moves = []

        def to(self, target):
            self.moves.append(target)

        def generate(self, **kwargs):
            raise RuntimeError("generation failed")

    codec, model = Model(), Model()
    generator = module.adapt_nodes(object, Base)["OrpheusGenerate"]()
    with pytest.raises(RuntimeError, match="generation failed"):
        generator.generate_speech(
            (codec, model, None, "cpu"), "Hello", "baddy", "none", "none", 0.6, 0.95, 1.1, 2700
        )
    assert model.moves == [device, "cpu"]
    assert codec.moves == [device, "cpu"]
