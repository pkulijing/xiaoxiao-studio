"""复用现有网站能力与核心样片素材，生成完整初版所需增量镜头。"""

import argparse
import importlib.util
from pathlib import Path

module_spec = importlib.util.spec_from_file_location(
    "bipartisan_production", Path(__file__).resolve().parents[1] / "bipartisan/produce.py"
)
module = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(module)
Production = module.Production


def make(directory, stage):
    production = Production(directory)
    spec = production.spec
    if stage == "images":
        for name, role in spec["characters"].items():
            if "image_prompt" in role:
                production.job(
                    "image_" + name,
                    {
                        "workflow": "moss",
                        "aspect": "landscape",
                        "prompt": role["image_prompt"],
                        "seed": role["seed"],
                    },
                )
        for name, plate in spec["plates"].items():
            production.job(
                "plate_" + name,
                {
                    "workflow": "moss",
                    "aspect": "landscape",
                    "prompt": plate["prompt"],
                    "seed": plate["seed"],
                },
            )
    elif stage == "audio":
        for shot in spec["shots"]:
            if shot["id"] not in spec["new_dialogue"]:
                continue
            role = spec["characters"][shot["character"]]
            production.job(
                "audio_" + shot["id"],
                {
                    "workflow": "tts",
                    "audio_model": "ming3",
                    "language": "English",
                    "prompt": shot["dialogue"],
                    "instruct": role["voice_prompt"],
                    "seed": role["seed"],
                },
            )
    elif stage == "voices":
        production.convert_voices()
    elif stage == "timing":
        production.prepare_timing()
    elif stage == "video":
        for shot in spec["shots"]:
            if shot["character"] == "narrator":
                continue
            image = production.state["image_" + shot["character"]]["result"]["outputs"][0]["id"]
            audio = production.state["padded_" + shot["id"]]["file"]["id"]
            production.job(
                "video_" + shot["id"],
                {
                    "workflow": "lip_sync",
                    "lip_sync_model": "soulx",
                    "target_id": image,
                    "reference_id": audio,
                },
            )
    elif stage == "broll":
        for name, plate in spec["plates"].items():
            image = production.state["plate_" + name]["result"]["outputs"][0]["id"]
            production.job(
                "broll_" + name,
                {
                    "workflow": "i2v",
                    "target_id": image,
                    "prompt": plate["motion"],
                    "seconds": plate["seconds"],
                    "seed": plate["seed"],
                },
            )
    elif stage == "music":
        production.job(
            "score",
            {
                "workflow": "music",
                "music_engine": "heartmula3",
                "music_mode": "instrumental",
                "music_seconds": 90,
                "music_language": "unknown",
                "seed": 5720,
                "prompt": "Instrumental political drama underscore, sparse low piano notes, sustained quiet cello and strings, slow restrained solemn orchestral tension, dry understated atmosphere, no vocals, no singing, no choir, no drums, no percussion, 68 BPM",
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=["images", "audio", "voices", "timing", "video", "broll", "music"]
    )
    make(Path(__file__).resolve().parent, parser.parse_args().stage)
