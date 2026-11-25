"""65秒重剪：确定性文字地图、固定新闻时长、独立对白和配乐轨。"""

import fcntl
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FPS, RATE, W, H = 24, 48000, 1024, 576
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
CJK = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def command(args, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=600)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-5000:])
    return result


def font(size, bold=False):
    return ImageFont.truetype(BOLD if bold else FONT, size)


def build_plan():
    rows = [
        ("capitol", 0, 1, "broll"),
        ("datacenter", 1, 2.2, "broll"),
        ("grid", 2.2, 3.3, "broll"),
        ("protest", 3.3, 5, "broll"),
        ("P1", 5, 8.5, "talk"),
        ("T1", 8.5, 12, "talk"),
        ("T2", 12, 15.875, "talk"),
        ("datacenter", 15.875, 16.083333333333332, "broll"),
        ("grid", 16.083333333333332, 16.291666666666668, "broll"),
        ("capitol", 16.291666666666668, 16.5, "broll"),
        ("rejected", 16.5, 19, "graphic"),
        ("P2", 19, 20.8, "talk"),
        ("T3", 20.8, 22.6, "talk"),
        ("A1", 22.6, 25.2, "talk"),
        ("P3", 25.2, 28.5, "talk"),
        ("T4", 28.5, 32, "talk"),
        ("A2", 32, 34, "talk"),
        ("map", 34, 39, "graphic"),
        ("NEWS_A", 39, 47, "news"),
        ("NEWS_B", 47, 54.5, "news"),
        ("split", 54.5, 55, "split"),
        ("PM", 55, 63, "talk"),
        ("end", 63, 65, "graphic"),
    ]
    scenes = []
    for key, start, end, kind in rows:
        scenes.append(
            {
                "key": key,
                "start": start,
                "end": end,
                "kind": kind,
                "frames": round(end * FPS) - round(start * FPS),
            }
        )
    return scenes


def music_gain(t):
    if t < 0 or t >= 55:
        return 0
    if 31.0 <= t < 31.6:
        return 0
    return 0.24 if t < 34 else 0.36


def asset(directory, state, key):
    entry = state.get(key, {})
    path = directory / entry.get("local", "missing")
    if entry.get("status") != "completed" or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"{key}: missing completed real asset: {path}")
    return path


def map_image(directory, spec):
    data = json.loads((directory / "assets/countries.geojson").read_text())
    features = {x["properties"]["ADMIN"]: x for x in data["features"]}
    image = Image.new("RGB", (440, 290), "#101e30")
    draw = ImageDraw.Draw(image)

    def point(lon, lat):
        return (12 + (lon + 170) / 155 * 416, 15 + (85 - lat) / 70 * 240)

    for country in ["United States of America", "Canada", "Greenland", "Mexico"]:
        g = features[country]["geometry"]
        polygons = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for poly in polygons:
            pts = [point(lon, lat) for lon, lat, *_ in poly[0]]
            draw.polygon(
                pts,
                fill="#40586d" if country == "United States of America" else "#8093a2",
                outline="#c0cdd7",
                width=1,
            )
    for marker in spec["map"]["markers"]:
        x, y = point(marker["lon"], marker["lat"])
        draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#ffd16a", outline="white", width=1)
        draw.text((x, y + 11), marker["name"], font=font(10, True), fill="#ffe3a0", anchor="mt")
    draw.text(
        (220, 278),
        "● AI DATA CENTER  ·  SAME COORDINATES",
        font=font(10),
        fill="#e3c991",
        anchor="mm",
    )
    return image


def graphics(directory, spec):
    assets = directory / "assets"
    map_base = map_image(directory, spec)
    map_base.save(assets / "map_base.png")
    image = Image.new("RGB", (W, H), "#090f18")
    d = ImageDraw.Draw(image)
    for side in [0, 1]:
        x = side * 512
        image.paste(map_base, (x + 36, 145))
        d.text(
            (x + 256, 105),
            "OUTSIDE THE U.S." if side == 0 else "INSIDE THE U.S.",
            font=font(27, True),
            fill="#dbe8f1" if side == 0 else "#edb987",
            anchor="mm",
        )
        d.text(
            (x + 256, 464),
            "REAL INTERNATIONAL BORDERS" if side == 0 else "SATIRICAL IMAGINED MAP",
            font=font(16, True),
            fill="#9bb4ce" if side == 0 else "#edb987",
            anchor="mm",
        )
    d.line((512, 85, 512, 490), fill="#536274", width=2)
    d.text(
        (512, 47), "SAME PROJECT. TWO DEFINITIONS.", font=font(25, True), fill="white", anchor="mm"
    )
    image.save(assets / "graphic_map.png")
    for key, title, color in [
        ("NEWS_A", "DEMOCRATS KEEP DATA CENTERS OUT", "#164379"),
        ("NEWS_B", "TRUMP BRINGS AI JOBS HOME", "#8e1e2c"),
    ]:
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        overlay.paste(map_base, (568, 105))
        d.rectangle((568, 78, 1008, 105), fill=color)
        d.text((788, 92), "CANADA · AI PROJECT", font=font(13, True), fill="white", anchor="mm")
        d.rectangle((0, 431, 1024, 487), fill=color)
        d.text((24, 458), title, font=font(27, True), fill="white", anchor="lm")
        d.rectangle((0, 487, 1024, 517), fill="#e8edf3")
        name = "LAWRENCE O'DONNELL" if key == "NEWS_A" else "LAURA INGRAHAM"
        d.text(
            (24, 502),
            name + " · FICTIONAL SATIRICAL DRAMATIZATION",
            font=font(14, True),
            fill="#111c2c",
            anchor="lm",
        )
        credit = (
            "Portrait ref: David Shankbone · CC BY 3.0 · adapted"
            if key == "NEWS_A"
            else "Portrait ref: Howard Brier · CC BY 2.0 · adapted"
        )
        d.rectangle((500, 550, 1024, 576), fill="#0c1422")
        d.text((1012, 565), credit, font=font(11), fill="#d0d9e4", anchor="rm")
        overlay.save(assets / f"overlay_{key}.png")
    image = Image.new("RGB", (W, H), "#19212b")
    d = ImageDraw.Draw(image)
    d.rectangle((180, 65, 844, 520), fill="#ece9df")
    d.text(
        (512, 150), "DOMESTIC DATA CENTER PLAN", font=font(25, True), fill="#283544", anchor="mm"
    )
    for y in range(210, 350, 28):
        d.rectangle((255, y, 770, y + 5), fill="#b4b1a9")
    d.rounded_rectangle((230, 378, 794, 472), radius=3, outline="#a51e2c", width=7)
    d.text((512, 426), "REJECTED", font=font(55, True), fill="#a51e2c", anchor="mm")
    image.save(assets / "graphic_rejected.png")
    image = Image.new("RGB", (W, H), "black")
    d = ImageDraw.Draw(image)
    d.text((512, 253), "A BIPARTISAN SOLUTION", font=font(43, True), fill="#eee9de", anchor="mm")
    d.text((512, 319), "FICTIONAL POLITICAL SATIRE", font=font(20), fill="#c6b48c", anchor="mm")
    d.text(
        (512, 515),
        "Music: Jeff Beal · House of Cards Main Title Theme",
        font=font(12),
        fill="#a5a5a5",
        anchor="mm",
    )
    d.text(
        (512, 540),
        "News music: SaraBiT Media · media.sarabit.com",
        font=font(12),
        fill="#a5a5a5",
        anchor="mm",
    )
    image.save(assets / "graphic_end.png")


def pcm(path, seconds, offset=0, normalize=False, loudness=-18):
    count = round(seconds * RATE)
    filters = (
        f"loudnorm=I={loudness}:TP=-2:LRA=7," if normalize else ""
    ) + f"aresample={RATE},asetpts=N/SR/TB,apad,atrim=end_sample={count}"
    data = command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            str(offset),
            "-t",
            str(seconds),
            "-i",
            str(path),
            "-vn",
            "-af",
            filters,
            "-ar",
            str(RATE),
            "-ac",
            "2",
            "-f",
            "f32le",
            "pipe:1",
        ]
    ).stdout
    count = round(seconds * RATE)
    a = np.frombuffer(data, dtype="<f4").reshape(-1, 2)
    if len(a) != count:
        raise ValueError("audio sample length mismatch")
    return a


def mix(directory, spec, state):
    out = directory / "output"
    track = np.zeros((65 * RATE, 2), dtype=np.float64)
    for shot in spec["shots"]:
        source = directory / state["padded_" + shot["id"]]["local"]
        a = pcm(source, shot["end"] - shot["start"], normalize=True, loudness=-16)
        begin = round(shot["start"] * RATE)
        track[begin : begin + len(a)] += a * 0.85
    rng = np.random.default_rng(6300)

    def tone(start, seconds, frequency, level, noise=0):
        t = np.arange(round(seconds * RATE)) / RATE
        envelope = np.exp(-t * 25)
        a = (np.sin(t * 2 * np.pi * frequency) + rng.normal(0, noise, len(t))) * envelope * level
        i = round(start * RATE)
        track[i : i + len(a)] += a[:, None]

    # Identical denial stamps and a restrained cup sound; music is sourced recordings.
    for t in [11.8, 16.6]:
        tone(t, 0.2, 95, 0.22, 0.4)
    tone(56.8, 0.32, 1350, 0.10, 0.1)
    track[55 * RATE : 63 * RATE] += rng.normal(0, 0.0003, (8 * RATE, 2))
    music_spec = spec["music"]["recordings"]
    political = pcm(
        directory / music_spec["political"]["file"],
        34,
        music_spec["political"]["source_start"],
        True,
    )
    news = pcm(directory / music_spec["news"]["file"], 13, music_spec["news"]["source_start"], True)
    music_track = np.zeros_like(track)
    music_track[: 34 * RATE] = political
    music_track[34 * RATE : 39 * RATE] = news[: 5 * RATE]
    # Identical musical phrase reinforces the two contradictory victory claims.
    music_track[39 * RATE : 47 * RATE] = news[5 * RATE : 13 * RATE]
    music_track[47 * RATE : 55 * RATE] = news[5 * RATE : 13 * RATE]
    gain = np.array([music_gain(i / RATE) for i in range(65 * RATE)])
    music_track *= gain[:, None]
    combined = track + music_track
    peak = float(np.max(np.abs(combined)))
    if peak > 0.83:
        combined *= 0.83 / peak
    # Prevent codec tails from becoming a non-silent final card in the PCM master.
    combined[63 * RATE :] = 0
    for name, data in [
        ("music_stem.wav", music_track),
        ("dialogue_fx.wav", track),
        ("mix.wav", combined),
    ]:
        payload = np.asarray(data, dtype="<f4").tobytes()
        r = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-f",
                "f32le",
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-i",
                "pipe:0",
                "-c:a",
                "pcm_s16le",
                str(out / name),
            ],
            input=payload,
            capture_output=True,
            timeout=60,
        )
        if r.returncode:
            raise RuntimeError(r.stderr.decode())
    return {
        "mix_peak": float(np.max(np.abs(combined))),
        "music_peak_after_55": float(np.max(np.abs(music_track[55 * RATE :]))),
        "mix_peak_after_63": float(np.max(np.abs(combined[63 * RATE :]))),
    }


def stamp(seconds, ass=False):
    unit = 100 if ass else 1000
    ticks = round(seconds * unit)
    whole, decimal = divmod(ticks, unit)
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}.{decimal:02}" if ass else f"{h:02}:{m:02}:{s:02},{decimal:03}"


def subtitles(directory, spec, state):
    out = directory / "output"
    header = "[Script Info]\nScriptType: v4.00+\nPlayResX: 1024\nPlayResY: 576\nWrapStyle: 0\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    header += "Style: Chinese,Noto Sans CJK SC,24,&H00FFFFFF,&H00FFFFFF,&H00101010,&HA0000000,0,0,0,0,100,100,0,0,1,2,1,2,35,35,34,1\n"
    header += "Style: Label,DejaVu Sans,15,&H00FFFFFF,&H00FFFFFF,&H00101010,&HA0000000,1,0,0,0,100,100,0,0,3,2,0,7,18,18,15,1\n"
    header += "Style: Title,DejaVu Sans,36,&H00FFFFFF,&H00FFFFFF,&H00101010,&HA0000000,1,0,0,0,100,100,0,0,1,2,1,5,20,20,0,1\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    labels = [
        "Dialogue: 3,0:00:00.00,0:01:03.00,Label,,0,0,0,,FICTIONAL SATIRE · SYNTHETIC VOICES\n",
        "Dialogue: 2,0:00:00.10,0:00:01.00,Label,,0,0,0,,{\\an8\\pos(512,90)}A BIPARTISAN SOLUTION\n",
        "Dialogue: 2,0:00:10.95,0:00:12.00,Title,,0,0,0,,{\\c&H3333DD&\\frz-8\\pos(800,375)}VETO\n",
        "Dialogue: 2,0:00:55.00,0:01:00.00,Label,,0,0,0,,{\\an1\\pos(25,445)\\fs21}PRIME MINISTER OF CANADA\n",
        "Dialogue: 2,0:00:55.00,0:01:00.00,Chinese,,0,0,0,,{\\an1\\pos(25,480)\\fs20}加拿大总理 · 剧中虚构人物\n",
    ]
    events = []
    srts = []
    for i, shot in enumerate(spec["shots"], 1):
        timing = state["padded_" + shot["id"]]["parameters"]
        start = shot["start"] + shot["leading"]
        end = min(
            shot["end"] - 0.10,
            shot["start"] + max(timing["speech_end"] + 0.28, shot["leading"] + 1.0),
        )
        text = shot["subtitle_zh"]
        events.append(
            f"Dialogue: 0,{stamp(start, True)},{stamp(end, True)},Chinese,,0,0,0,,{text}\n"
        )
        srts.append(f"{i}\n{stamp(start)} --> {stamp(end)}\n{text}\n")
    (out / "subtitles.srt").write_text("\n".join(srts), encoding="utf-8")
    (out / "labels.ass").write_text(header + "".join(labels), encoding="utf-8")
    (out / "subtitles.ass").write_text(header + "".join(labels + events), encoding="utf-8")


def render_scene(directory, state, scene, index, rendered):
    key, kind = scene["key"], scene["kind"]
    out = directory / "output"
    dest = out / f"scene_{index:02}.mp4"
    frames = scene["frames"]
    extra = []
    if kind in ["talk", "news"]:
        source = asset(directory, state, "video_" + key)
        args = ["-i", str(source)]
        filters = "[0:v]fps=24,scale=1024:576,setsar=1,tpad=stop_mode=clone:stop_duration=1[v]"
        if kind == "news":
            args += ["-loop", "1", "-i", str(directory / "assets" / f"overlay_{key}.png")]
            filters += ";[v][1:v]overlay=0:0[vout]"
        else:
            filters = filters.replace("[v]", "[vout]")
    elif kind == "broll":
        source = directory / "assets" / f"broll_{key}.mp4"
        if not source.is_file():
            source = asset(directory, state, "broll_" + key)
        args = ["-i", str(source)]
        filters = "[0:v]fps=24,scale=1024:576,setsar=1,tpad=stop_mode=clone:stop_duration=4[vout]"
    elif kind == "split":
        args = [
            "-sseof",
            "-0.1",
            "-i",
            str(rendered["NEWS_A"]),
            "-sseof",
            "-0.1",
            "-i",
            str(rendered["NEWS_B"]),
        ]
        filters = "[0:v]fps=24,scale=512:288,tpad=stop_mode=clone:stop_duration=1[a];[1:v]fps=24,scale=512:288,tpad=stop_mode=clone:stop_duration=1[b];[a][b]hstack,pad=1024:576:0:144:color=0x090f18,setsar=1[vout]"
    else:
        source = directory / "assets" / f"graphic_{key}.png"
        args = ["-loop", "1", "-framerate", "24", "-i", str(source)]
        filters = "[0:v]scale=1024:576,setsar=1[vout]"
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            *args,
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            filters,
            "-map",
            "[vout]",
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
            *extra,
            str(dest),
        ]
    )
    rendered[key] = dest
    return dest


def edit(directory):
    directory = Path(directory).resolve()
    with (directory / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _edit(directory)


def _edit(directory):
    out = directory / "output"
    out.mkdir(exist_ok=True)
    spec = json.loads((directory / "project.json").read_text())
    state = json.loads((directory / "run.json").read_text())
    scenes = build_plan()
    graphics(directory, spec)
    audio_qa = mix(directory, spec, state)
    subtitles(directory, spec, state)
    entries = []
    rendered = {}
    for i, scene in enumerate(scenes):
        dest = render_scene(directory, state, scene, i, rendered)
        entries.append(f"file '{dest.name}'\n")
        print("rendered", scene["key"], flush=True)
    (out / "scenes.txt").write_text("".join(entries))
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
            str(out / "scenes.txt"),
            "-c:v",
            "copy",
            "-an",
            str(out / "picture.mp4"),
        ]
    )
    width, height = spec["export_size"]
    for name, ass, crf in [
        ("v2-preview.mp4", "subtitles.ass", "22"),
        ("v2-final.mp4", "subtitles.ass", "18"),
        ("v2-no-subs.mp4", "labels.ass", "18"),
    ]:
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
                f"scale={width}:{height}:flags=lanczos,ass={ass}",
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-t",
                "65",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                crf,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                name,
            ],
            cwd=out,
        )
    shutil.copy2(out / "v2-preview.mp4", out / "preview.mp4")
    shutil.copy2(directory / "sources.json", out / "sources.json")
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            "40",
            "-i",
            str(out / "v2-preview.mp4"),
            "-frames:v",
            "1",
            str(out / "poster.jpg"),
        ]
    )
    manifest = {
        **spec,
        "status": "rendered_pending_visual_qa",
        "timeline": scenes,
        "audio_qa": audio_qa,
        "upscale": f"1024x576 generated motion; Lanczos {width}x{height} export",
        "asset_sources": "sources.json",
        "production_state": "../run.json",
        "generated_image_tool": "image_gen.imagegen; model and price not exposed",
        "outputs": {
            name: {
                "bytes": (out / name).stat().st_size,
                "sha256": hashlib.sha256((out / name).read_bytes()).hexdigest(),
            }
            for name in ["v2-preview.mp4", "v2-final.mp4", "v2-no-subs.mp4", "subtitles.srt"]
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    (out / "timeline.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(audio_qa), flush=True)
    return manifest


if __name__ == "__main__":
    edit(Path(__file__).resolve().parent)
