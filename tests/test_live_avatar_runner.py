from pathlib import Path

from minimax.live_avatar_runner import LiveAvatarRunner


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
    source = runner.text_source()
    assert source.key == "${TOKEN_PART}"
    assert source.available
