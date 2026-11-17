"""音乐工作流的原生参数、模式隔离和边界契约。"""

from pathlib import Path

import pytest

from minimax.music_workflow import MusicWorkflow, music_capabilities


def options(**updates):
    return {"prompt": "warm acoustic pop", "lyrics": "[Verse]\n晚风吹过街角", **updates}


def test_song_uses_official_xl_sft_parameters_and_one_duration():
    graph = MusicWorkflow().build(
        **options(music_seconds=180), seed=17, prefix="minimax-mobile/a/result"
    )
    assert graph["model"]["inputs"]["unet_name"] == "acestep_v1.5_xl_sft_bf16.safetensors"
    assert graph["text"]["inputs"]["type"] == "ace"
    assert graph["encode"]["inputs"]["duration"] == 180
    assert graph["latent"]["inputs"]["seconds"] == 180
    assert graph["encode"]["inputs"]["seed"] == graph["sample"]["inputs"]["seed"] == 17
    assert graph["sample"]["inputs"]["steps"] == 50
    assert graph["sample"]["inputs"]["cfg"] == 7
    assert graph["save"]["class_type"] == "MinimaxSaveAudio"
    assert graph["save"]["inputs"]["filename_prefix"] == "minimax-mobile/a/result"


def test_instrumental_drops_lyrics_and_uses_native_marker():
    graph = MusicWorkflow().build(
        **options(music_mode="instrumental"), seed=1, prefix="safe/result"
    )
    assert graph["encode"]["inputs"]["lyrics"] == "[Instrumental]"
    assert graph["encode"]["inputs"]["language"] == "unknown"


@pytest.mark.parametrize(
    "updates",
    [
        {"prompt": " "},
        {"prompt": "x" * 2001},
        {"lyrics": ""},
        {"lyrics": "x" * 6001},
        {"music_mode": "other"},
        {"music_seconds": 29},
        {"music_seconds": 181},
        {"music_seconds": True},
        {"music_seconds": float("nan")},
        {"bpm": 9},
        {"bpm": 301},
        {"bpm": 120.0},
        {"music_language": "no-such-language"},
        {"music_key": "H major"},
        {"music_timesignature": "5"},
    ],
)
def test_invalid_music_parameters_fail(updates):
    with pytest.raises(ValueError):
        MusicWorkflow().build(**options(**updates), seed=1, prefix="safe/result")


@pytest.mark.parametrize(
    "seed,prefix", [(True, "safe/result"), (-1, "safe/result"), (1, "../other")]
)
def test_seed_and_output_paths_are_restricted(seed, prefix):
    with pytest.raises(ValueError):
        MusicWorkflow().build(**options(), seed=seed, prefix=prefix)


def native_info():
    info = {name: {} for name in MusicWorkflow.NODES}
    info["UNETLoader"] = {"input": {"required": {"unet_name": [[MusicWorkflow.MODEL]]}}}
    info["DualCLIPLoader"] = {
        "input": {
            "required": {"clip_name1": [[MusicWorkflow.TEXT, MusicWorkflow.LM]], "type": [["ace"]]}
        }
    }
    info["VAELoader"] = {"input": {"required": {"vae_name": [[MusicWorkflow.VAE]]}}}
    return info


def test_capabilities_require_nodes_and_model_visibility():
    info = native_info()
    assert music_capabilities(lambda: info)["available"]
    del info["VAEDecodeAudio"]
    assert not music_capabilities(lambda: info)["available"]
    info = native_info()
    info["UNETLoader"]["input"]["required"]["unet_name"] = [[]]
    assert not music_capabilities(lambda: info)["available"]
    assert not music_capabilities(lambda: {})["available"]
    assert not music_capabilities(lambda: None)["available"]


def test_existing_workflow_facade_builds_music():
    from minimax.mobile_workflows import MobileWorkflows

    graph = MobileWorkflows(Path("/unused")).build(
        "music", **options(), seed=3, prefix="safe/result"
    )
    assert graph["sample"]["inputs"]["seed"] == 3
