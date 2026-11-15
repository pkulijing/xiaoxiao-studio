"""逐段裁掉AAC填充后合并；解码逐文件进行，避免长口播同时打开数百个输入。"""

import shutil
import signal
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from minimax.media_probe import MediaProbe


def command(argv, *, check=lambda: None, timeout=120):
    check()
    process = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
    )
    started = time.monotonic()
    try:
        while True:
            check()
            if time.monotonic() - started > timeout:
                raise TimeoutError("媒体处理超时")
            try:
                stdout, stderr = process.communicate(timeout=0.1)
                if process.returncode:
                    raise RuntimeError("媒体处理失败：" + stderr.decode(errors="replace")[-500:])
                return stdout
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGKILL)
            process.wait(timeout=3)
        process.stdout.close()
        process.stderr.close()


def assemble(paths, output, check):
    if not paths:
        raise ValueError("没有可合并的口播片段")
    with tempfile.TemporaryDirectory(prefix="minimax-live-merge-") as temporary:
        folder = Path(temporary)
        audio, manifest, staged = folder / "audio.wav", folder / "clips.txt", folder / "final.mp4"
        total, entries = 0, []
        with wave.open(str(audio), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            for index, path in enumerate(paths):
                check()
                duration = MediaProbe.video(path, min_duration=0.001, max_duration=2.93)[2]
                count = round(duration * 16000)
                silent = folder / f"silent-{index:04}.mp4"
                # AAC的负预滚时间戳会给concat视频引入64ms偏移；先分离无音轨视频。
                pcm = command(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-i",
                        str(path),
                        "-map",
                        "0:a:0",
                        "-af",
                        f"aresample=16000,apad,atrim=end_sample={count},asetpts=PTS-STARTPTS",
                        "-ac",
                        "1",
                        "-f",
                        "s16le",
                        "pipe:1",
                        "-map",
                        "0:v:0",
                        "-c:v",
                        "copy",
                        "-an",
                        str(silent),
                    ],
                    check=check,
                    timeout=10,
                )
                if len(pcm) != count * 2:
                    raise ValueError("口播音轨样本数不符")
                target.writeframes(pcm)
                escaped = str(silent.resolve()).replace("'", "'\\''")
                entries.append(f"file '{escaped}'\nduration {duration:.9f}\n")
                total += duration
        manifest.write_text("".join(entries))
        command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(manifest),
                "-i",
                str(audio),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-t",
                f"{total:.9f}",
                "-movflags",
                "+faststart",
                str(staged),
            ],
            check=check,
        )
        MediaProbe.video(staged, min_duration=0.001, max_duration=1800.05)
        check()
        shutil.copyfile(staged, output)
