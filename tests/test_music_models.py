"""多个原生音乐模型的输入隔离和真实时长连线。"""

import pytest

from minimax.music_workflow import MusicWorkflow, music_capabilities


def graph(engine):
    return MusicWorkflow().build(
        prompt="acoustic,peaceful",
        lyrics="[Verse]\n这一首测试歌",
        music_engine=engine,
        music_seconds=150,
        seed=43,
        prefix="minimax-mobile/sample/result",
    )


def test_minimax_uses_native_duration_and_preserves_caption():
    value = graph("minimax3")
    assert value["model"]["inputs"]["unet_name"] == "minimax_music3_dit_int8_convrot.safetensors"
    assert value["text"]["inputs"]["type"] == "minimax"
    assert value["encode"]["inputs"]["caption"] == "acoustic,peaceful"
    assert value["latent"]["inputs"]["seconds"] == ["encode", 1]
    assert value["sample"]["inputs"]["steps"] == 30
    assert value["sample"]["inputs"]["cfg"] == 1.7


def test_yue_uses_integrated_checkpoint_and_planned_abc():
    value = graph("yue2")
    assert value["checkpoint"]["inputs"]["ckpt_name"] == "yue2_3b_int8_convrot.safetensors"
    assert value["abc"]["inputs"]["style"] == "acoustic,peaceful"
    assert value["encode"]["inputs"]["abc"] == ["abc", 0]
    assert value["latent"]["inputs"]["seconds"] == ["encode", 1]
    assert value["sample"]["inputs"]["sampler_name"] == "dpm_2"
    assert value["decode"]["inputs"]["vae"] == ["checkpoint", 2]


def test_heart_keeps_caption_and_uses_existing_wav_saver():
    value = graph("heartmula3")
    assert value["audio"]["class_type"] == "MinimaxHeartMuLa"
    assert value["audio"]["inputs"]["caption"] == "acoustic,peaceful"
    assert value["save"]["class_type"] == "MinimaxSaveAudio"


@pytest.mark.parametrize("engine", ["suno", "", [], True])
def test_unknown_models_rejected(engine):
    with pytest.raises(ValueError, match="模型"):
        graph(engine)


def test_capabilities_expose_all_models_without_misreporting_missing_weights():
    value = music_capabilities(lambda: {})
    assert {item["id"] for item in value["models"]} == {
        "minimax3",
        "yue2",
        "heartmula3",
    }
    assert not any(item["available"] for item in value["models"])


def test_default_is_heart_and_retired_ace_cannot_start_new_generation():
    value = MusicWorkflow().build(
        prompt="acoustic", lyrics="[Verse]\n测试", seed=1, prefix="safe/result"
    )
    assert value["audio"]["class_type"] == "MinimaxHeartMuLa"
    with pytest.raises(ValueError, match="停用"):
        graph("ace")
    capability = music_capabilities(lambda: {})
    assert capability["default_model"] == "heartmula3"
    assert next(m for m in capability["models"] if m["id"] == "minimax3")["tier"] == "research"
