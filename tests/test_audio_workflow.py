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


def test_morpheus_uses_upstream_nodes_and_fixed_speaker(tmp_path):
    graph = AudioWorkflow(tmp_path).build(
        "tts",
        audio_model="morpheus",
        prompt="Hello <chuckle> friend.",
        language="English",
        voice="baddy",
        seed=17,
        prefix="development/test",
    )
    assert graph["audio"]["class_type"] == "OrpheusGenerate"
    assert graph["audio"]["inputs"]["voice"] == "baddy"
    assert graph["audio"]["inputs"]["seed"] == 17
    assert graph["model"]["class_type"] == "OrpheusModelLoader"
    assert graph["audio"]["inputs"]["model"] == ["model", 0]
    assert graph["save"]["inputs"]["audio"] == ["audio", 0]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"language": "Chinese"},
        {"voice": "tara"},
        {"instruct": "whisper"},
        {"reference": "reference.wav"},
        {"prompt": "a" * 1001},
    ],
)
def test_morpheus_rejects_unsupported_controls(tmp_path, kwargs):
    with pytest.raises(ValueError):
        AudioWorkflow(tmp_path).build(
            "tts",
            audio_model="morpheus",
            prefix="development/test",
            **({"prompt": "Hello", "language": "English", "voice": "baddy"} | kwargs),
        )


def test_voxcpm2_supports_auto_language_and_optional_reference_text(tmp_path):
    wf = AudioWorkflow(tmp_path)
    # Controllable / basic cloning without reference_text and arbitrary language tag.
    graph = wf.build(
        "tts",
        audio_model="voxcpm2",
        prompt="哎呀今天总算忙完了！",
        language="Auto",
        reference="minimax-mobile/ref.wav",
        instruct="四川话，热情爽朗",
        reference_text="",
        prefix="minimax-mobile/job/result",
    )
    assert graph["audio"]["class_type"] == "MinimaxSpeech"
    assert graph["audio"]["inputs"]["audio_model"] == "voxcpm2"
    assert graph["reference"]["inputs"]["audio"] == "minimax-mobile/ref.wav"
    assert graph["audio"]["inputs"]["reference_text"] == ""

    with pytest.raises(ValueError, match="请填写音色描述或选择参考音频"):
        wf.build(
            "tts",
            audio_model="voxcpm2",
            prompt="你好",
            language="Auto",
            prefix="minimax-mobile/job/result",
        )
