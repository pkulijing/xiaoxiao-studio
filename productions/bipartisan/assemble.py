"""合成本片已生成的镜头，保留合成配音标识并导出字幕。"""

import json
import math
import subprocess
from pathlib import Path


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=300)


def probe(path):
    return json.loads(
        run(
            "ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)
        ).stdout
    )


def stamp(seconds, *, ass=False):
    units = round(seconds * (100 if ass else 1000))
    fraction = units % (100 if ass else 1000)
    whole = units // (100 if ass else 1000)
    h, m, s = whole // 3600, whole // 60 % 60, whole % 60
    return f"{h}:{m:02}:{s:02}.{fraction:02}" if ass else f"{h:02}:{m:02}:{s:02},{fraction:03}"


def assemble(directory):
    directory = Path(directory)
    spec = json.loads((directory / "project.json").read_text())
    state = json.loads((directory / "run.json").read_text())
    output = directory / "output"
    output.mkdir(exist_ok=True)
    fps = spec["output"]["fps"]
    timeline, entries, srts, events = [], [], [], []
    start = 0.0
    for index, shot in enumerate(spec["shots"]):
        timing = state.get("padded_" + shot["id"], {}).get("parameters", {})
        if timing.get("hold_after") != shot["hold_after"]:
            raise ValueError(f"镜头停顿参数与生成记录不一致：{shot['id']}")
        entry = state["video_" + shot["id"]]
        if entry["status"] != "completed":
            raise ValueError(f"镜头尚未完成：{shot['id']}")
        source = directory / entry["local"]
        data = probe(source)
        frames = math.ceil(float(data["format"]["duration"]) * fps - 0.001)
        duration = frames / fps
        normalized = output / f"clip_{index:02}.mp4"
        run(
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(source),
            "-vf",
            f"fps={fps},scale=1024:576,setsar=1,tpad=stop_mode=clone:stop_duration=0.1",
            "-af",
            f"aresample=48000,apad,atrim=duration={duration},asetpts=PTS-STARTPTS",
            "-t",
            str(duration),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(normalized),
        )
        entries.append(f"file '{normalized.name}'\n")
        end = start + duration
        speech_end = end - shot["hold_after"]
        text = shot["subtitle_zh"]
        srts.append(f"{index + 1}\n{stamp(start + 0.18)} --> {stamp(speech_end)}\n{text}\n")
        events.append(
            f"Dialogue: 0,{stamp(start + 0.18, ass=True)},{stamp(speech_end, ass=True)},Chinese,,0,0,0,,{text}"
        )
        timeline.append(
            {
                **shot,
                "start": start,
                "end": end,
                "duration": duration,
                "video_job": entry["id"],
                "source": entry["local"],
            }
        )
        start = end
    (output / "clips.txt").write_text("".join(entries))
    (output / "subtitles.srt").write_text("\n".join(srts), encoding="utf-8")
    (output / "subtitles.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1024\nPlayResY: 576\nWrapStyle: 0\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Chinese,Noto Sans CJK SC,27,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,1,2,1,2,45,45,34,1\n"
        "Style: Label,Noto Sans CJK SC,17,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,3,1,0,7,22,22,18,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 1,0:00:00.00,{stamp(start, ass=True)},Label,,0,0,0,,虚构政治讽刺 · 合成配音 / FICTIONAL SATIRE · SYNTHETIC VOICES\n"
        + "\n".join(events)
        + "\n",
        encoding="utf-8",
    )
    temporary = output / "joined.mp4"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(output / "clips.txt"),
        "-c",
        "copy",
        str(temporary),
    )
    # 无字幕母版仍保留虚构与合成声音标识。
    label = "drawtext=fontfile=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc:text='虚构政治讽刺 · 合成配音 / FICTIONAL SATIRE':fontsize=17:fontcolor=white:box=1:boxcolor=black@0.6:x=22:y=18"
    for name, vf in [("master.mp4", label), ("preview.mp4", "ass=subtitles.ass")]:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                "joined.mp4",
                "-vf",
                vf,
                "-af",
                "loudnorm=I=-18:TP=-1.5:LRA=7",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                name,
            ],
            cwd=output,
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
    run(
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-ss",
        "0.6",
        "-i",
        str(output / "preview.mp4"),
        "-frames:v",
        "1",
        str(output / "poster.jpg"),
    )
    manifest = {
        "title": spec["title"],
        "status": "preview",
        "fictional": True,
        "synthetic_voices": True,
        "duration": start,
        "fps": fps,
        "width": 1024,
        "height": 576,
        "shots": timeline,
        "voice_sources": spec.get("voice_sources", {}),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps({"preview": str(output / "preview.mp4"), "duration": start}, ensure_ascii=False)
    )
    return manifest


if __name__ == "__main__":
    assemble(Path(__file__).resolve().parent)
