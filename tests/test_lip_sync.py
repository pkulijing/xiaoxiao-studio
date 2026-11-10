import json
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from minimax.lip_sync import LipSyncRunner


@pytest.fixture
def media(tmp_path):
    image = tmp_path / "人像 $(touch SHOULD_NOT_EXIST).png"
    Image.new("RGB", (128, 129), "orange").save(image)
    audio = tmp_path / "声音 ;.wav"
    with wave.open(str(audio), "wb") as file:
        file.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x01" * 24000)
    return image, audio


def fake_app(tmp_path, behavior="success"):
    app = tmp_path / "app with spaces"
    (app / "scripts").mkdir(parents=True)
    (app / "scripts/__init__.py").touch()
    (app / "scripts/inference.py").write_text(
        "import argparse,json,subprocess\n"
        "from pathlib import Path\n"
        "p=argparse.ArgumentParser()\n"
        "p.add_argument('--inference_config')\n"
        "p.add_argument('--result_dir')\n"
        "a,_=p.parse_known_args()\n"
        "r=json.loads(Path(a.inference_config).read_text())['portrait']\n"
        "d=Path(a.result_dir)/'v15';d.mkdir(parents=True)\n"
        + (
            "subprocess.run(['ffmpeg','-v','error','-y','-loop','1','-i',r['video_path'],"
            "'-i',r['audio_path'],'-t','1','-c:v','libx264','-pix_fmt','yuv420p',"
            "'-c:a','aac',str(d/'result.mp4')],check=True)\n"
            if behavior == "success"
            else "print('Error occurred during processing: no face')\n"
        )
    )
    return app


def test_main_flow_preserves_source_and_handles_untrusted_names(tmp_path, media):
    image, audio = media
    original = image.read_bytes(), audio.read_bytes()
    app = fake_app(tmp_path)
    out = tmp_path / "输出 with spaces"
    result = LipSyncRunner(app, Path(sys.executable)).run(image, audio, out)
    assert result == out / "video.mp4"
    assert result.is_file()
    metadata = json.loads((out / "metadata.json").read_text())
    assert metadata["audio_seconds"] == pytest.approx(1)
    assert metadata["width"] == 128 and metadata["height"] == 130
    assert (image.read_bytes(), audio.read_bytes()) == original
    assert not (app / "SHOULD_NOT_EXIST").exists()


def test_upstream_zero_exit_without_result_is_failure(tmp_path, media):
    app = fake_app(tmp_path, "empty")
    out = tmp_path / "output"
    with pytest.raises(RuntimeError, match="未生成"):
        LipSyncRunner(app, Path(sys.executable)).run(*media, out)
    assert not (out / "video.mp4").exists()
    assert "no face" in (out / "worker.log").read_text()


def test_existing_output_directory_is_never_overwritten(tmp_path, media):
    out = tmp_path / "output"
    out.mkdir()
    (out / "keep").write_text("keep")
    with pytest.raises(FileExistsError):
        LipSyncRunner(fake_app(tmp_path), Path(sys.executable)).run(*media, out)
    assert (out / "keep").read_text() == "keep"


@pytest.mark.parametrize("case", ["missing_image", "bad_image", "bad_audio", "empty_audio"])
def test_reject_bad_inputs_before_creating_output(tmp_path, media, case):
    image, audio = media
    if case == "missing_image":
        image.unlink()
    elif case == "bad_image":
        image.write_bytes(b"not an image")
    elif case == "bad_audio":
        audio.write_bytes(b"not an audio")
    else:
        with wave.open(str(audio), "wb") as file:
            file.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
    out = tmp_path / "output"
    with pytest.raises((OSError, ValueError)):
        LipSyncRunner(fake_app(tmp_path), Path(sys.executable)).run(image, audio, out)
    assert not out.exists()


def test_runtime_missing_is_clear(tmp_path, media):
    with pytest.raises(FileNotFoundError, match="MuseTalk"):
        LipSyncRunner(tmp_path / "absent", Path(sys.executable)).run(*media, tmp_path / "out")


def test_preserves_venv_interpreter_symlink(tmp_path):
    interpreter = tmp_path / "venv/bin/python"
    interpreter.parent.mkdir(parents=True)
    interpreter.symlink_to(sys.executable)
    assert LipSyncRunner(tmp_path, interpreter).python == interpreter


def test_long_audio_is_rejected_without_truncating(tmp_path, media):
    image, audio = media
    with wave.open(str(audio), "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x01" * 8000 * 61)
    with pytest.raises(ValueError, match="60"):
        LipSyncRunner(fake_app(tmp_path), Path(sys.executable)).run(image, audio, tmp_path / "out")


def test_timeout_leaves_log_and_no_success_file(tmp_path, media):
    app = fake_app(tmp_path)
    (app / "scripts/inference.py").write_text("import time;time.sleep(20)")
    out = tmp_path / "out"
    with pytest.raises(subprocess.TimeoutExpired):
        LipSyncRunner(app, Path(sys.executable), timeout=0.1).run(*media, out)
    assert not (out / "video.mp4").exists()


@pytest.mark.parametrize("ignore_term", [False, True])
def test_close_reaps_inference_and_its_child_and_refuses_new_work(tmp_path, ignore_term):
    app = fake_app(tmp_path)
    pid_file = tmp_path / "pids"
    (app / "scripts/inference.py").write_text(
        "import os,sys,time,subprocess,signal\nfrom pathlib import Path\n"
        + ("signal.signal(signal.SIGTERM,signal.SIG_IGN)\n" if ignore_term else "")
        + "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(20)'])\n"
        f"Path({str(pid_file)!r}).write_text(str(os.getpid())+' '+str(p.pid))\n"
        "time.sleep(20)\n"
    )
    runner = LipSyncRunner(app, Path(sys.executable))
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            runner._infer, tmp_path / "request", tmp_path / "result", tmp_path / "log", 8
        )
        deadline = time.monotonic() + 5
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert pid_file.exists()
        runner.close()
        with pytest.raises(RuntimeError):
            future.result(timeout=5)
    for pid in pid_file.read_text().split():
        state = Path(f"/proc/{pid}/stat")
        assert not state.exists() or state.read_text().split()[2] == "Z"
    with pytest.raises(RuntimeError, match="停止"):
        runner._infer(tmp_path / "request", tmp_path / "result", tmp_path / "log2", 8)
