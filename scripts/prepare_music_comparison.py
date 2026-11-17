"""准备公开Suno案例与来源证据，不生成音乐、不输出歌词。"""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx

from minimax.mobile_launcher import MobileLauncher
from minimax.mobile_service import MobileService
from minimax.music_comparison import measure, parse_public_case, probe
from minimax.repo_paths import main_checkout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--match-reference", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config, _, _ = MobileLauncher(root, main_checkout(root)).configuration()
    config.data_dir = args.data_dir.resolve()
    folder = config.data_dir / "music-comparison"
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "case.json").exists():
        if args.match_reference:
            service = MobileService(config)
            try:
                case = json.loads((folder / "case.json").read_text())
                original = service.file_path(case["reference_file"]["id"])
                if hashlib.sha256(original.read_bytes()).hexdigest() != case["source_audio_sha256"]:
                    raise ValueError("参考原文件与记录哈希不符")
                if case.get("reference_matched_file"):
                    try:
                        service.file_path(case["reference_matched_file"]["id"])
                    except (KeyError, ValueError):
                        case.pop("reference_matched_file")
                    else:
                        print("参考匹配版已存在，未覆盖")
                        return
                metrics = case["reference_analysis"]
                destination = service.roots["input"] / (str(uuid4()) + ".wav")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-i",
                        str(original),
                        "-af",
                        f"volume={metrics['gain_db']:.8f}dB",
                        "-c:a",
                        "pcm_s16le",
                        str(destination),
                    ],
                    check=True,
                    timeout=180,
                )
                info = probe(destination)
                with service.lock:
                    case["reference_matched_file"] = service._register(
                        "input",
                        destination.name,
                        0,
                        0,
                        "audio/wav",
                        info["duration"],
                        info["sample_rate"],
                        info["channels"],
                        display_name="Suno v4.5 · 音量匹配版.wav",
                    )
                (folder / "case.json").write_text(
                    json.dumps(case, ensure_ascii=False, indent=2) + "\n"
                )
                print("Suno音量匹配版已登记，原始MP3未修改")
                return
            finally:
                service.close()
        raise FileExistsError("案例已准备，拒绝覆盖")
    case = parse_public_case(args.html.read_text(), "13")
    audio = folder / "suno-original.mp3"
    with httpx.stream("GET", case["source_audio"], follow_redirects=True, timeout=120) as reply:
        reply.raise_for_status()
        with audio.open("xb") as stream:
            for chunk in reply.iter_bytes():
                stream.write(chunk)
    info = probe(audio)
    case.update(
        reference_info=info,
        music_seconds=round(info["duration"]),
        source_audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
        reference_analysis=measure(audio),
    )
    if not 30 <= case["music_seconds"] <= 180:
        raise ValueError("公开案例超出现有共同生成时长范围")
    service = MobileService(config)
    try:
        path = service.roots["input"] / (str(uuid4()) + ".mp3")
        shutil.copyfile(audio, path)
        with service.lock:
            case["reference_file"] = service._register(
                "input",
                path.name,
                0,
                0,
                "audio/mpeg",
                info["duration"],
                info["sample_rate"],
                info["channels"],
                display_name="Suno v4.5 · 公开中文案例13.mp3",
            )
        (folder / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n")
        print(
            json.dumps(
                {
                    "case": case["id"],
                    "duration": info["duration"],
                    "input_sha256": case["lyrics_sha256"],
                    "reference_file": case["reference_file"]["id"],
                }
            )
        )
    finally:
        service.close()


if __name__ == "__main__":
    main()
