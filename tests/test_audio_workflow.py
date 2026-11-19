import pytest

from minimax.audio_workflow import AudioWorkflow


def test_tts_workflow_returns_audio_and_saved_output(tmp_path):
    graph = AudioWorkflow(tmp_path).build(
        "tts", prompt="你好", instruct="成熟女声", prefix="mobile/job"
    )
    assert graph["audio"]["class_type"] == "MinimaxSpeech"
    assert graph["audio"]["inputs"]["audio_model"] == "ming3"
    assert graph["save"]["class_type"] == "MinimaxSaveAudio"
    assert graph["save"]["inputs"]["audio"] == ["audio", 0]


def test_conversion_has_both_audio_inputs(tmp_path):
    graph = AudioWorkflow(tmp_path).build(
        "voice_convert",
        audio_model="meanvc2",
        target="mobile/source.wav",
        reference="mobile/ref.wav",
        prefix="mobile/job",
        conversion_mode="preserve",
    )
    assert graph["source"]["inputs"]["audio"] == "mobile/source.wav"
    assert graph["reference"]["inputs"]["audio"] == "mobile/ref.wav"


@pytest.mark.parametrize("length", [8000, 8001])
def test_long_tts_script_limit(tmp_path, length):
    workflow = AudioWorkflow(tmp_path)
    if length > 8000:
        with pytest.raises(ValueError, match="过长"):
            workflow.build("tts", prompt="a" * length, instruct="calm", prefix="mobile/job")
    else:
        graph = workflow.build("tts", prompt="a" * length, instruct="calm", prefix="mobile/job")
        assert len(graph["audio"]["inputs"]["text"]) == length


@pytest.mark.parametrize(
    "kwargs",
    [
        {"prompt": ""},
        {"audio_model": "unknown"},
        {"seed": -1},
        {"audio_model": "qwen_custom_voice", "voice": "unknown"},
        {"audio_model": "cosyvoice3", "reference": None},
    ],
)
def test_invalid_inputs(tmp_path, kwargs):
    with pytest.raises(ValueError):
        AudioWorkflow(tmp_path).build("tts", prefix="mobile/job", **kwargs)
