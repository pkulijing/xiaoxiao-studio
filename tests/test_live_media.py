import subprocess

import pytest

from minimax.live_media import assemble, command
from minimax.media_probe import MediaProbe


def test_real_audio_clock_does_not_accumulate_aac_padding(tmp_path):
    paths = []
    for index in range(3):
        path = tmp_path / f"chunk-{index}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=blue:s=512x512:r=25",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=16000",
                "-t",
                "2.88",
                "-c:v",
                "libx264",
                "-bf",
                "0",
                "-c:a",
                "aac",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            check=True,
        )
        paths.append(path)
    output = tmp_path / "final.mp4"
    assemble(paths, output, lambda: None)
    assert MediaProbe.video(output, max_duration=10) == (512, 512, 8.64)


def test_cancel_prevents_command_start_and_nonzero_is_failure(tmp_path):
    marker = tmp_path / "marker"

    def stop():
        raise InterruptedError("stop")

    with pytest.raises(InterruptedError):
        command(["touch", str(marker)], check=stop)
    assert not marker.exists()
    with pytest.raises(RuntimeError):
        command(["ffprobe", str(tmp_path / "missing")])
