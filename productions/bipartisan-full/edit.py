"""将完整分镜精确编排为90秒，独立对白、音效、音乐和字幕可重复合成。"""

import array
import importlib.util
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

module_spec = importlib.util.spec_from_file_location(
    "core_edit", Path(__file__).resolve().parents[1] / "bipartisan/assemble.py"
)
core = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(core)
FPS, RATE = 24, 48000


def command(args, *, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, timeout=300)


def seconds(path):
    data = core.probe(path)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    return (
        float(video.get("duration") or data["format"]["duration"])
        if video
        else float(data["format"]["duration"])
    )


def build_plan(directory, spec, state):
    directory = Path(directory)
    scenes = []
    by_id = {shot["id"]: shot for shot in spec["shots"]}

    def add(key, frames, kind):
        scenes.append({"key": key, "frames": frames, "kind": kind})

    def talk(key):
        shot = by_id[key]
        timing = state["padded_" + key]["parameters"]
        if timing["hold_after"] != shot["hold_after"]:
            raise ValueError(f"停顿与已生成音轨不符：{key}")
        if state["video_" + key]["status"] != "completed":
            raise ValueError(f"镜头未完成：{key}")
        add(
            key,
            math.ceil(seconds(directory / state["video_" + key]["local"]) * FPS - 0.001),
            "talk",
        )

    for key in ("capitol", "datacenter", "protest"):
        add(key, 4 * FPS, "broll")
    talk("S02")
    talk("S03")
    add("veto", 2 * FPS, "graphic")
    talk("S04")
    add("rejected", 2 * FPS, "graphic")
    add("meeting", 108, "broll")
    for key in ("S05a", "S05b", "S06a", "S06b", "S06c", "S07a", "S07b"):
        talk(key)
    add("signing", 108, "broll")
    add("news", 0, "graphic")
    talk("S09")
    add("end", 2 * FPS, "graphic")
    news = next(s for s in scenes if s["key"] == "news")
    news["frames"] = round(spec["target_seconds"] * FPS) - sum(s["frames"] for s in scenes)
    if not 6 * FPS <= news["frames"] <= 18 * FPS:
        raise ValueError("实际对白时长超出本版时间分配，请调整剪辑，不截断台词")
    cursor = 0
    for scene in scenes:
        scene.update(
            start=cursor / FPS, end=(cursor + scene["frames"]) / FPS, duration=scene["frames"] / FPS
        )
        cursor += scene["frames"]
    return scenes


def pcm(path, count):
    result = command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(path),
            "-vn",
            "-af",
            f"aresample={RATE},apad,atrim=end_sample={count},asetpts=PTS-STARTPTS",
            "-ar",
            str(RATE),
            "-ac",
            "2",
            "-f",
            "s16le",
            "pipe:1",
        ]
    )
    if len(result.stdout) != count * 4:
        raise ValueError("音轨采样数量与时间轴不符")
    return result.stdout


def write_wave(path, data):
    with wave.open(str(path), "wb") as target:
        target.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        target.writeframes(data)


def add_pcm(track, data, start):
    target = array.array("h", track)
    source = array.array("h", data)
    if sys.byteorder != "little":
        target.byteswap()
        source.byteswap()
    offset = round(start * RATE) * 2
    if offset < 0 or offset + len(source) > len(target):
        raise ValueError("音轨超出时间轴")
    for index, value in enumerate(source):
        target[offset + index] = max(-32768, min(32767, target[offset + index] + value))
    if sys.byteorder != "little":
        target.byteswap()
    track[:] = target.tobytes()


def edit(directory):
    directory = Path(directory).resolve()
    spec = json.loads((directory / "project.json").read_text())
    state = json.loads((directory / "run.json").read_text())
    export_width, export_height = spec.get("export_size", [1920, 1080])
    output = directory / "output"
    output.mkdir(exist_ok=True)
    if state.get("score", {}).get("status") != "completed":
        raise ValueError("配乐尚未完成")
    scenes = build_plan(directory, spec, state)
    by_id = {shot["id"]: shot for shot in spec["shots"]}
    total = round(spec["target_seconds"] * RATE)
    track = bytearray(total * 4)
    subtitles, events, entries = [], [], []
    for index, scene in enumerate(scenes):
        key, kind, frames = scene["key"], scene["kind"], scene["frames"]
        destination = output / f"scene_{index:02}.mp4"
        if kind == "talk":
            source = directory / state["video_" + key]["local"]
            args = ["-i", str(source)]
            vf = f"fps={FPS},scale=1024:576,setsar=1,tpad=stop_mode=clone:stop_duration=0.1"
            audio_path = directory / state["padded_" + key]["local"]
            add_pcm(track, pcm(audio_path, frames * RATE // FPS), scene["start"])
            shot = by_id[key]
            begin, end = scene["start"] + 0.18, scene["end"] - shot["hold_after"]
            subtitles.append((begin, end, shot["subtitle_zh"]))
        elif kind == "broll":
            entry = state["broll_" + key]
            if entry["status"] != "completed":
                raise ValueError(f"背景镜头未完成：{key}")
            source = directory / entry["local"]
            duration = seconds(source)
            args = ["-i", str(source)]
            vf = f"setpts=PTS*{scene['duration'] / duration:.9f},fps={FPS},scale=1024:576,setsar=1,tpad=stop_mode=clone:stop_duration=0.2"
        else:
            source = directory / "assets" / f"graphic_{key}.png"
            args = ["-loop", "1", "-framerate", str(FPS), "-i", str(source)]
            vf = "scale=1024:576,setsar=1"
        command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                *args,
                "-vf",
                vf,
                "-frames:v",
                str(frames),
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                str(destination),
            ]
        )
        entries.append(f"file '{destination.name}'\n")
    narration = directory / state["padded_S01"]["local"]
    narration_duration = seconds(narration)
    add_pcm(track, pcm(narration, round(narration_duration * RATE)), 0.6)
    subtitles.append(
        (0.78, 0.6 + narration_duration - by_id["S01"]["hold_after"], by_id["S01"]["subtitle_zh"])
    )
    stamp = directory / "assets/stamp.wav"
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=color=brown:amplitude=0.85:sample_rate=48000:duration=0.18",
            "-af",
            "lowpass=f=1800,afade=t=out:st=0:d=0.18",
            "-ar",
            str(RATE),
            "-ac",
            "2",
            str(stamp),
        ]
    )
    stamp_pcm = pcm(stamp, round(0.18 * RATE))
    for scene in scenes:
        if scene["key"] in {"veto", "rejected"}:
            add_pcm(track, stamp_pcm, scene["start"] + 0.08)
            subtitles.append(
                (
                    scene["start"],
                    scene["end"],
                    "总统否决境外方案。" if scene["key"] == "veto" else "国会否决境内方案。",
                )
            )
    news = next(s for s in scenes if s["key"] == "news")
    middle = (news["start"] + news["end"]) / 2
    subtitles.extend(
        [
            (news["start"], middle, "民主党：成功阻止数据中心落户美国。"),
            (middle, news["end"], "特朗普：成功推动美国 AI 基础设施回流。"),
        ]
    )
    write_wave(output / "dialogue_fx.wav", track)
    (output / "scenes.txt").write_text("".join(entries))
    command(
        [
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
            str(output / "scenes.txt"),
            "-c:v",
            "copy",
            "-an",
            str(output / "picture.mp4"),
        ]
    )
    # Keep silence through the meeting's deadlock and central exchange, and cut before Canada's reaction.
    core_start = next(s for s in scenes if s["key"] == "meeting")["end"]
    core_end = next(s for s in scenes if s["key"] == "signing")["start"]
    canada_start = next(s for s in scenes if s["key"] == "S09")["start"]
    music = directory / state["score"]["local"]
    level = f"if(between(t,{core_start},{core_end})+gte(t,{canada_start}),0,0.09)"
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(output / "dialogue_fx.wav"),
            "-stream_loop",
            "-1",
            "-i",
            str(music),
            "-filter_complex",
            f"[1:a]aresample={RATE},volume='{level}':eval=frame[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-18:TP=-1.5:LRA=7[a]",
            "-map",
            "[a]",
            "-t",
            str(spec["target_seconds"]),
            "-ar",
            str(RATE),
            "-ac",
            "2",
            str(output / "mix.wav"),
        ]
    )
    header = "[Script Info]\nScriptType: v4.00+\nPlayResX: 1024\nPlayResY: 576\nWrapStyle: 0\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Chinese,Noto Sans CJK SC,25,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,1,2,1,2,45,45,30,1\nStyle: Label,Noto Sans CJK SC,16,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,3,1,0,1,20,20,8,1\nStyle: Title,DejaVu Sans,30,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,1,0,0,0,100,100,0,0,1,1,1,5,20,20,0,1\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    label = f"Dialogue: 2,0:00:00.00,{core.stamp(spec['target_seconds'], ass=True)},Label,,0,0,0,,虚构政治讽刺 · 合成配音 / FICTIONAL SATIRE · SYNTHETIC VOICES\n"
    opening = "Dialogue: 1,0:00:00.25,0:00:02.70,Title,,0,0,0,,A BIPARTISAN SOLUTION\n"
    srts = []
    for index, (start, end, text) in enumerate(sorted(subtitles), 1):
        events.append(
            f"Dialogue: 0,{core.stamp(start, ass=True)},{core.stamp(end, ass=True)},Chinese,,0,0,0,,{text}\n"
        )
        srts.append(
            f"{index}\n{core.stamp(start)} --> {core.stamp(end)}\n"
            + text.replace("\\N", "\n")
            + "\n"
        )
    (output / "subtitles.srt").write_text("\n".join(srts), encoding="utf-8")
    (output / "subtitles.ass").write_text(
        header + label + opening + "".join(events), encoding="utf-8"
    )
    (output / "labels.ass").write_text(header + label + opening, encoding="utf-8")
    for name, ass in [("preview.mp4", "subtitles.ass"), ("master.mp4", "labels.ass")]:
        command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                "picture.mp4",
                "-i",
                "mix.wav",
                "-vf",
                f"scale={export_width}:{export_height}:flags=lanczos,ass={ass}",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-t",
                str(spec["target_seconds"]),
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-b:v",
                "1400k",
                "-maxrate",
                "1700k",
                "-bufsize",
                "3400k",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                name,
            ],
            cwd=output,
        )
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            "21",
            "-i",
            str(output / "preview.mp4"),
            "-frames:v",
            "1",
            str(output / "poster.jpg"),
        ]
    )
    manifest = {
        "title": spec["title"],
        "status": "first_cut",
        "duration": spec["target_seconds"],
        "fps": FPS,
        "width": export_width,
        "height": export_height,
        "generated_size": [1024, 576],
        "image_model": spec["image_model"],
        "upscale": "Lanczos export",
        "fictional": True,
        "synthetic_voices": True,
        "shots": scenes,
        "dialogue": spec["shots"],
        "voice_sources": spec["voice_sources"],
        "map": json.loads((directory / "assets/map_source.json").read_text()),
        "score_job": state["score"]["id"],
        "music_silent_between": [core_start, core_end],
        "music_cuts_at": canada_start,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                "preview": str(output / "preview.mp4"),
                "seconds": spec["target_seconds"],
                "scenes": len(scenes),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return manifest


if __name__ == "__main__":
    edit(Path(__file__).resolve().parent)
