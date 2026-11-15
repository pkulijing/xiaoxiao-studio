"""同一热会话固定短句基准；无LLM调用，输出与冷/热时间独立记录。"""

import argparse
import json
import shutil
import time
from pathlib import Path

from minimax.audio_transcriber import AudioTranscriber
from minimax.chat_avatar_runner import ChatAvatarRunner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output = args.output.resolve()
    repo = Path(__file__).resolve().parents[3]
    runner = ChatAvatarRunner(repo)
    args.output.mkdir(parents=True, exist_ok=True)
    image = (
        runner.root
        / "docs/26-持续口播与实时数字人/assets/results/combined-short/runtime/portrait.png"
    )
    report = {"llm_used": False, "turns": []}
    start = time.perf_counter()
    try:
        runner.prepare(
            {"instruct": "温柔清晰的成年女性，普通话，自然聊天语气"},
            image,
            args.output,
            lambda event: print(json.dumps(event), flush=True),
            lambda: None,
        )
        report["prepare_seconds"] = time.perf_counter() - start
        print(json.dumps({"prepared": report["prepare_seconds"]}), flush=True)
        for index, text in enumerate(
            ("你好，我今天心情很好。", "我们可以一起聊聊周末的计划。", "你刚才说的建议很有意思。")
        ):
            before = time.perf_counter()
            list(runner.video.events({"action": "reset"}))
            audio = runner._say(text, lambda: None, lambda: None)
            spoken = time.perf_counter() - before
            if index == 0:
                shutil.copyfile(audio, args.output / "asr-source.wav")
            row = {"text": text, "tts_seconds": spoken, "chunks": []}

            def emit(event, record=row, start=before):
                record["chunks"].append(
                    {
                        "path": event["path"],
                        "seconds": event["seconds"],
                        "ready_seconds": time.perf_counter() - start,
                    }
                )

            runner._video_audio(audio, emit, lambda: None, lambda: None)
            runner._finish_video(emit, lambda: None, lambda: None)
            row["elapsed_seconds"] = time.perf_counter() - before
            report["turns"].append(row)
            audio.unlink()
            print(json.dumps(row, ensure_ascii=False), flush=True)
        before = time.perf_counter()
        report["asr_text"] = AudioTranscriber(repo).transcribe(args.output / "asr-source.wav")
        report["asr_seconds"] = time.perf_counter() - before
        (args.output / "metrics.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        )
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
