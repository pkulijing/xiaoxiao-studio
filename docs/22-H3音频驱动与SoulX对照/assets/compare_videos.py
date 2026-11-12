"""统一缩放、配回同一原声，输出完整并排视频与等时刻抽帧。"""

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw


def run(*argv):
    subprocess.run([str(a) for a in argv], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left", type=Path, required=True)
    parser.add_argument("--right", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--width", type=int, default=512)
    parser.add_argument("--height", type=int, default=512)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    duration = float(
        json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_format",
                    "-of",
                    "json",
                    str(args.audio),
                ]
            )
        )["format"]["duration"]
    )
    filters = (
        f"[0:v]fps=24,scale={args.width}:{args.height},setsar=1,"
        "drawtext=text='SoulX Pro':x=12:y=12:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.6[l];"
        f"[1:v]fps=24,scale={args.width}:{args.height},setsar=1,"
        "drawtext=text='H3':x=12:y=12:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.6[r];"
        "[l][r]hstack=inputs=2[v]"
    )
    video = args.output / "comparison.mp4"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-n",
        "-i",
        args.left,
        "-i",
        args.right,
        "-i",
        args.audio,
        "-filter_complex",
        filters,
        "-map",
        "[v]",
        "-map",
        "2:a:0",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        video,
    )
    times = [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5]
    if duration > 6:
        times = [0.5, 2, 3.5, 4.4, 5.1, 6.2, 7.7, 9.1]
    tile_width = args.width // 2
    tile_height = args.height // 2
    contact = Image.new("RGB", (tile_width * 4, (tile_height + 24) * 4), "white")
    draw = ImageDraw.Draw(contact)
    for index, at in enumerate(times):
        frame = args.output / f"frame-{at:g}.png"
        run("ffmpeg", "-v", "error", "-n", "-ss", str(at), "-i", video, "-frames:v", "1", frame)
        with Image.open(frame) as picture:
            for model in range(2):
                crop = picture.crop((model * args.width, 0, (model + 1) * args.width, args.height))
                crop = crop.resize((tile_width, tile_height), Image.Resampling.LANCZOS)
                x = (index % 4) * tile_width
                y = (index // 4 * 2 + model) * (tile_height + 24)
                contact.paste(crop, (x, y + 24))
                draw.text(
                    (x + 4, y + 4), f"{'SoulX' if model == 0 else 'H3'} t={at:g}s", fill="black"
                )
    contact.save(args.output / "contact.jpg", quality=92)


if __name__ == "__main__":
    main()
