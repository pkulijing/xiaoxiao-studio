from pathlib import Path

import pytest
from PIL import Image

from minimax.audio_media import AudioMedia
from minimax.live_avatar_runner import LiveAvatarRunner
from tests.test_audio_reference_http import recording


def test_speech_worker_uses_breeze_environment_and_does_not_receive_llm_keys(tmp_path, monkeypatch):
    captured = {}

    class Worker:
        def __init__(self, argv, **kwargs):
            captured.update(argv=argv, **kwargs)

    monkeypatch.setattr("minimax.live_avatar_runner.NativeWorker", Worker)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture-private-key")
    monkeypatch.setenv("LIVE_LLM_API_KEY", "fixture-other-key")
    monkeypatch.setenv("PYTHONPATH", "/fixture/foreign")
    runner = LiveAvatarRunner(Path(__file__).resolve().parents[1])
    runner.root = tmp_path
    runner._worker("speech", tmp_path)
    assert captured["argv"][0] == str(tmp_path / "third_party/audio-breeze/.venv/bin/python")
    assert captured["cwd"] == tmp_path / "third_party/audio-breeze"
    assert captured["env"]["TORCHINDUCTOR_CACHE_DIR"] == str(
        tmp_path / "third_party/audio-breeze/.compile-cache"
    )
    present_names = set(captured["env"])
    unexpected = {"DEEPSEEK_API_KEY", "LIVE_LLM_API_KEY", "PYTHONPATH"} & present_names
    assert not unexpected


def test_llm_config_is_read_verbatim_without_environment_interpolation(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN_PART", "fixture-expanded")
    (tmp_path / ".env.local").write_text(
        "LIVE_LLM_BASE_URL=https://provider.invalid/v1\nLIVE_LLM_MODEL=fixture\nLIVE_LLM_API_KEY='${TOKEN_PART}'\n"
    )
    runner = LiveAvatarRunner(Path(__file__).resolve().parents[1])
    runner.root = tmp_path
    runner.repo = tmp_path
    source = runner.text_source()
    assert source.key == "${TOKEN_PART}"
    assert source.available


@pytest.mark.parametrize("mode", ["reference", "description"])
def test_run_passes_selected_reference_to_breeze_for_multiple_sentences(
    tmp_path, monkeypatch, mode
):
    image, original = tmp_path / "face.png", tmp_path / "original.wav"
    Image.new("RGB", (512, 512)).save(image)
    original.write_bytes(recording())
    captured = []

    class Worker:
        index = 0

        def events(self, request, check):
            check()
            captured.append(request)
            if request["action"] == "speak":
                name = f"speech-{self.index:04}.wav"
                (tmp_path / name).write_bytes(recording())
                yield {
                    "event": "speech",
                    "path": name,
                    "index": self.index,
                    "seconds": 8,
                    "compute_seconds": 0.1,
                }
                self.index += 1

        def close(self):
            pass

    runner = LiveAvatarRunner(Path(__file__).resolve().parents[1])
    monkeypatch.setattr(runner, "_worker", lambda kind, folder: Worker())
    runner.run(
        {
            "voice_mode": mode,
            "_reference_path": str(original),
            "reference_text": "准确的录音文字",
            "instruct": "" if mode == "reference" else "清晰女声",
            "language": "Chinese",
            "live_source": "text",
            "prompt": "这是第一句比较完整的口播正文。" * 12,
        },
        image,
        tmp_path,
        lambda _: None,
        lambda: None,
    )
    init = next(row for row in captured if row["action"] == "init" and "instruct" in row)
    if mode == "reference":
        prepared = Path(init["reference"])
        assert prepared != original
        assert AudioMedia.inspect(prepared, max_duration=30).sample_rate == 24000
        assert init["reference_text"] == "准确的录音文字" and init["instruct"] == ""
    else:
        assert not init.get("reference") and not init.get("reference_text")
        assert init["instruct"] == "清晰女声"
    assert sum(row["action"] == "speak" for row in captured) >= 2
