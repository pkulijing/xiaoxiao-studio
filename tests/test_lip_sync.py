import json
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from minimax.lip_sync import LipSyncRunner as RealRunner


def LipSyncRunner(app, python, **kwargs):
    return RealRunner(
        app, python, models=app / "models", worker=app / "scripts/inference.py", **kwargs
    )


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
    (app / "models").mkdir()
    (app / "generate_video.py").touch()
    (app / "scripts/__init__.py").touch()
    (app / "scripts/inference.py").write_text(
        "import json,os,sys,subprocess,time\n"
        "from pathlib import Path\n"
        "for line in sys.stdin:\n"
        " r=json.loads(Path(json.loads(line)['config']).read_text())\n"
        " print(json.dumps({'event':'accepted'}),flush=True)\n"
        + (
            " subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-loop','1','-i',r['image'],"
            "'-i',r['audio'],'-t','1','-c:v','libx264','-pix_fmt','yuv420p',"
            "'-c:a','aac',r['output']],check=True)\n"
            if behavior == "success"
            else (
                " sys.stdout.write('partial');sys.stdout.flush();time.sleep(20)\n"
                if behavior == "partial"
                else " Path(r['log']).write_text('no face')\n"
            )
        )
        + " print(json.dumps({'ok':True,'worker_pid':os.getpid()}),flush=True)\n"
    )
    return app


def test_main_flow_preserves_source_and_handles_untrusted_names(tmp_path, media):
    image, audio = media
    original = image.read_bytes(), audio.read_bytes()
    app = fake_app(tmp_path)
    out = tmp_path / "输出 with spaces"
    runner = LipSyncRunner(app, Path(sys.executable))
    try:
        result = runner.run(image, audio, out)
    finally:
        runner.close()
    assert result == out / "video.mp4"
    assert result.is_file()
    metadata = json.loads((out / "metadata.json").read_text())
    assert metadata["audio_seconds"] == pytest.approx(1)
    assert (metadata["width"], metadata["height"]) == (576, 580)
    assert (image.read_bytes(), audio.read_bytes()) == original
    assert not (app / "SHOULD_NOT_EXIST").exists()


@pytest.mark.parametrize(
    ("source", "expected", "canvas"),
    [
        ((1600, 900), (1024, 576), (1024, 576)),
        ((900, 1600), (576, 1024), (576, 1024)),
        ((1001, 703), (820, 576), (832, 576)),
    ],
)
def test_real_runner_retains_input_aspect_and_only_removes_alignment_padding(
    tmp_path, media, source, expected, canvas
):
    image, audio = media
    Image.new("RGB", source, "orange").save(image)
    app = fake_app(tmp_path)
    runner = LipSyncRunner(app, Path(sys.executable))
    infer = runner._infer
    seen = []

    def inspect(config, log):
        request = json.loads(config.read_text())
        with Image.open(request["image"]) as prepared:
            seen.append(prepared.size)
        assert (request["width"], request["height"]) == canvas
        return infer(config, log)

    runner._infer = inspect
    out = tmp_path / "retained-aspect"
    try:
        result = runner.run(image, audio, out)
    finally:
        runner.close()
    metadata = json.loads((out / "metadata.json").read_text())
    assert (metadata["width"], metadata["height"]) == expected
    probe = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(result)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == expected
    assert seen == [canvas]


def test_upstream_zero_exit_without_result_is_failure(tmp_path, media):
    app = fake_app(tmp_path, "empty")
    out = tmp_path / "output"
    runner = LipSyncRunner(app, Path(sys.executable))
    try:
        with pytest.raises(RuntimeError, match="未生成"):
            runner.run(*media, out)
    finally:
        runner.close()
    assert not (out / "video.mp4").exists()
    assert "no face" in (out / "worker.log").read_text()


def test_exif_rotation_is_applied_before_aspect_selection(tmp_path, media):
    image, audio = media
    picture = Image.new("RGB", (96, 160), "orange")
    exif = Image.Exif()
    exif[274] = 6
    picture.save(image, format="JPEG", exif=exif)
    original = image.read_bytes()
    app = fake_app(tmp_path)
    runner = LipSyncRunner(app, Path(sys.executable))
    out = tmp_path / "oriented"
    try:
        runner.run(image, audio, out)
    finally:
        runner.close()
    metadata = json.loads((out / "metadata.json").read_text())
    assert metadata["source_size"] == [160, 96]
    assert (metadata["width"], metadata["height"]) == (960, 576)
    assert image.read_bytes() == original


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
    with pytest.raises(FileNotFoundError, match="SoulX"):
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
        future = pool.submit(runner._infer, tmp_path / "request", tmp_path / "log")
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
        runner._infer(tmp_path / "request", tmp_path / "log2")


def test_reuses_worker_and_release_allows_a_new_worker(tmp_path, media):
    runner = LipSyncRunner(fake_app(tmp_path), Path(sys.executable))
    try:
        for name in ("first", "second"):
            runner.run(*media, tmp_path / name)
        first = json.loads((tmp_path / "first/metadata.json").read_text())
        second = json.loads((tmp_path / "second/metadata.json").read_text())
        assert first["worker_pid"] == second["worker_pid"]
        runner.release()
        runner.run(*media, tmp_path / "third")
        third = json.loads((tmp_path / "third/metadata.json").read_text())
        assert third["worker_pid"] != first["worker_pid"]
    finally:
        runner.close()


def test_partial_response_cannot_bypass_timeout(tmp_path, media):
    runner = LipSyncRunner(fake_app(tmp_path, "partial"), Path(sys.executable), timeout=0.2)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            runner.run(*media, tmp_path / "out")
        assert not (tmp_path / "out/video.mp4").exists()
    finally:
        runner.close()


def test_worker_exiting_before_acceptance_is_restarted_once(tmp_path, media):
    app = fake_app(tmp_path)
    script = app / "scripts/inference.py"
    original = script.read_text()
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"marker=Path({str(app / 'first-start')!r})\n"
        "if not marker.exists():\n marker.touch();sys.stdin.readline();sys.exit(0)\n" + original
    )
    runner = LipSyncRunner(app, Path(sys.executable))
    try:
        result = runner.run(*media, tmp_path / "out")
        assert result.is_file()
    finally:
        runner.close()


def test_worker_failure_after_acceptance_is_not_retried(tmp_path, media):
    app = fake_app(tmp_path)
    starts = app / "starts"
    (app / "scripts/inference.py").write_text(
        "import json,sys\nfrom pathlib import Path\n"
        f'with Path({str(starts)!r}).open("a") as f:f.write("1\\n")\n'
        'sys.stdin.readline()\nprint(json.dumps({"event":"accepted"}),flush=True)\n'
    )
    runner = LipSyncRunner(app, Path(sys.executable))
    try:
        with pytest.raises(RuntimeError, match="停止"):
            runner.run(*media, tmp_path / "out")
        assert starts.read_text() == "1\n"
    finally:
        runner.close()


def test_broken_pipe_cleanup_does_not_prevent_preacceptance_restart(tmp_path, media, monkeypatch):
    app = fake_app(tmp_path)
    path = app / "scripts/inference.py"
    original = path.read_text()
    marker, ready = app / "started-once", app / "stdin-closed"
    path.write_text(
        "import os,sys,time\nfrom pathlib import Path\n"
        f"marker=Path({str(marker)!r})\n"
        "if not marker.exists():\n marker.touch();os.close(0)\n"
        f" Path({str(ready)!r}).touch()\n time.sleep(20)\n" + original
    )
    runner = LipSyncRunner(app, Path(sys.executable))
    get_worker = runner._get_worker

    def wait_for_closed_stdin():
        process = get_worker()
        deadline = time.monotonic() + 2
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        return process

    monkeypatch.setattr(runner, "_get_worker", wait_for_closed_stdin)
    try:
        assert runner.run(*media, tmp_path / "out").is_file()
    finally:
        runner.close()


def test_close_before_selector_wait_wakes_without_job_timeout(tmp_path, monkeypatch):
    import threading

    import minimax.lip_sync as module

    app = fake_app(tmp_path)
    (app / "scripts/inference.py").write_text(
        "import sys,time\nsys.stdin.readline()\ntime.sleep(20)\n"
    )
    runner = LipSyncRunner(app, Path(sys.executable), timeout=0.8)
    registered, resume = threading.Event(), threading.Event()
    selector_type = module.selectors.DefaultSelector

    class PausedSelector(selector_type):
        def register(self, *args, **kwargs):
            result = super().register(*args, **kwargs)
            registered.set()
            assert resume.wait(2)
            return result

    monkeypatch.setattr(module.selectors, "DefaultSelector", PausedSelector)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(runner._infer, tmp_path / "request", tmp_path / "log")
        try:
            assert registered.wait(2)
            runner.close()
            started = time.monotonic()
            resume.set()
            with pytest.raises(RuntimeError):
                future.result(timeout=0.4)
            assert time.monotonic() - started < 0.4
        finally:
            resume.set()
            runner.close()
