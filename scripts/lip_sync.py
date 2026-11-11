#!/usr/bin/env python3
"""人物图片 + 语音对口型；--serve 打开独立本机操作页。"""

import argparse
import json
import signal
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minimax.lip_sync import LipSyncRunner  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def create_ui(runner, output_root):
    import gradio as gr

    def generate(image, audio):
        if not image or not audio:
            raise gr.Error("请先选择人物图片和语音")
        try:
            result = runner.run(Path(image), Path(audio), output_root / uuid.uuid4().hex)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            raise gr.Error(str(error)) from error
        metrics = json.loads((result.parent / "metadata.json").read_text())
        return str(result), f"完成，用时 {metrics['elapsed_seconds']:.1f} 秒。"

    def release():
        runner.release()
        return "模型已释放，下次生成会重新加载。"

    with gr.Blocks(title="人物图片语音对口型") as ui:
        gr.Markdown(
            "# 人物图片语音对口型\n上传一张清晰的单人人像和一段语音，生成保留原语音的对口型视频。"
        )
        with gr.Row():
            image = gr.Image(label="人物图片", type="filepath", sources=["upload"])
            audio = gr.Audio(label="语音（最长 60 秒）", type="filepath", sources=["upload"])
        gr.Markdown(
            "请使用脸部居中、嘴部无遮挡的单人人像。图片会居中裁剪为 512×512，生成自然表情和轻微头动。"
        )
        gr.Markdown("连续生成更快；空闲约一分钟后自动释放。首次使用需要较长准备时间。")
        button = gr.Button("开始对口型", variant="primary")
        video = gr.Video(label="对口型视频", format="mp4", interactive=False)
        status = gr.Markdown()
        button.click(
            generate,
            [image, audio],
            [video, status],
            concurrency_limit=1,
            concurrency_id="generation",
            api_name="lip_sync",
        )
        gr.Button("释放模型").click(
            release,
            outputs=status,
            concurrency_limit=1,
            concurrency_id="generation",
            api_name="release_model",
        )
    return ui.queue(default_concurrency_limit=1, max_size=4)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--app", type=Path, default=main_checkout(ROOT) / "third_party/SoulX-FlashHead"
    )
    parser.add_argument(
        "--models", type=Path, default=main_checkout(ROOT) / "models/SoulX-FlashHead-1_3B"
    )
    parser.add_argument("--python", type=Path)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8190)
    args = parser.parse_args(argv)
    runner = LipSyncRunner(
        args.app, args.python or args.app / ".venv/bin/python", models=args.models
    )
    if args.serve:
        output_root = (args.output or ROOT / ".lip-sync").resolve()

        def interrupt(_signum, _frame):
            raise KeyboardInterrupt

        previous = signal.signal(signal.SIGTERM, interrupt)
        try:
            create_ui(runner, output_root).launch(
                server_name="127.0.0.1",
                server_port=args.port,
                share=False,
                allowed_paths=[str(output_root)],
            )
        finally:
            runner.close()
            signal.signal(signal.SIGTERM, previous)
        return 0
    if not args.image or not args.audio:
        parser.error("请提供 --image 和 --audio，或使用 --serve")
    try:
        result = runner.run(
            args.image,
            args.audio,
            args.output or ROOT / ".lip-sync" / uuid.uuid4().hex,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"对口型失败：{error}\n")
    finally:
        runner.close()
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
