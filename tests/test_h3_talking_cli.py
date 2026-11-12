import importlib.util
import json
import subprocess
import wave
from pathlib import Path

import pytest
from PIL import Image


@pytest.fixture
def cli():
    path = Path(__file__).resolve().parents[1] / "scripts/h3_talking.py"
    spec = importlib.util.spec_from_file_location("h3_talking_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("interrupted", [False, True])
def test_cli_complete_fixture_keeps_inputs_and_validates_media(
    cli, tmp_path, monkeypatch, interrupted
):
    image = tmp_path / "face.png"
    Image.new("RGB", (32, 32)).save(image)
    audio = tmp_path / "voice.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 62400)
    originals = image.read_bytes(), audio.read_bytes()
    media = tmp_path / "third_party/ComfyUI/output/fixture.mp4"
    media.parent.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=32x32:r=24:d=4.458333",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(media),
        ],
        check=True,
    )

    cancelled = []

    class Client:
        def __init__(self, **kwargs):
            pass

        def _request(self, path):
            return {"queue_running": [], "queue_pending": []}

        def submit(self, graph):
            assert graph["32"]["inputs"]["audio"] == ["31", 0]
            return "fixture-id"

        def wait(self, prompt_id, **kwargs):
            assert prompt_id == "fixture-id"
            if interrupted:
                raise KeyboardInterrupt
            return {"status": {"completed": True}}

        def interrupt(self, prompt_id):
            cancelled.append(prompt_id)

        def collect_videos(self, record):
            return ["fixture.mp4"]

    monkeypatch.setattr(cli, "ComfyClient", Client)
    monkeypatch.setattr(cli, "main_checkout", lambda root: tmp_path)
    output = tmp_path / "result"
    args = [
        "--image",
        str(image),
        "--audio",
        str(audio),
        "--output",
        str(output),
        "--width",
        "32",
        "--height",
        "32",
    ]
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            cli.main(args)
        assert cancelled == ["fixture-id"]
        metadata = json.loads((output / "metadata.json").read_text())
        assert metadata["state"] == "failed"
        assert metadata["prompt_id"] == "fixture-id"
        assert not (output / "video.mp4").exists()
        assert (image.read_bytes(), audio.read_bytes()) == originals
        return
    assert cli.main(args) == 0
    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["state"] == "completed"
    assert metadata["prompt_id"] == "fixture-id"
    assert (image.read_bytes(), audio.read_bytes()) == originals
    assert (output / "video.mp4").is_file()
    with pytest.raises(FileExistsError):
        cli.main(args)


def test_cli_rejects_missing_input_before_connecting(cli, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ComfyClient", lambda **kwargs: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        cli.main(
            [
                "--image",
                str(tmp_path / "missing.png"),
                "--audio",
                "missing.wav",
                "--output",
                str(tmp_path / "output"),
            ]
        )
    assert not (tmp_path / "output").exists()
