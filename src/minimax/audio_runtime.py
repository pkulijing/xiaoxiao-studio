"""独立语音 worker 生命周期：有界等待、检查退出码及实际 WAV。"""

import json
import os
import signal
import subprocess
import time
from contextlib import suppress
from pathlib import Path

from minimax.audio_media import AudioMedia
from minimax.audio_workflow import TTS_MAX_SECONDS


class AudioRunner:
    def __init__(self, runtime: Path):
        self.runtime = runtime

    def run(self, model: str, request: dict, folder: Path, *, interrupt=lambda: None, timeout=None):
        folder = folder.resolve(strict=True)
        source_duration = None
        if request.get("reference"):
            AudioMedia.inspect(Path(request["reference"]), max_duration=90)
        if model == "meanvc2":
            if not request.get("source") or not request.get("reference"):
                raise ValueError("声音转换需要源录音和目标参考音")
            source_duration = AudioMedia.inspect(Path(request["source"]), max_duration=600).duration
        if timeout is None:
            if source_duration:
                timeout = max(900, source_duration * 8 + 300)
            elif model in {"ming3", "breeze2", "voxcpm2"}:
                timeout = min(14400, max(1800, len(request.get("text", "")) * 4))
            else:
                timeout = 1800
        config = json.loads(self.runtime.read_text()).get(model, {})
        if not config.get("ready"):
            raise ValueError("语音模型尚未准备和验证完成")
        for key in ("python", "worker"):
            if not Path(config.get(key, "__missing__")).is_file():
                raise ValueError(f"语音运行资源缺失：{key}")
        output, metadata = folder / "output.wav", folder / "metadata.json"
        payload = {
            **request,
            "model_root": config["model_root"],
            "output": str(output),
            "metadata_output": str(metadata),
        }
        request_file = folder / "request.json"
        request_file.write_text(json.dumps(payload, ensure_ascii=False))
        environment = os.environ.copy()
        # ComfyUI 的 allocator 不能透传给独立环境的 CUDA Graph；运行配置仍可显式指定。
        for key in ("PYTORCH_CUDA_ALLOC_CONF", "PYTORCH_ALLOC_CONF"):
            environment.pop(key, None)
        environment.update(config.get("env", {}))
        # 上游运行环境独立，不能继承 ComfyUI 的 Python 模块搜索路径。
        environment.pop("PYTHONPATH", None)
        log = folder / "worker.log"
        with log.open("w+", errors="replace") as stream:
            process = subprocess.Popen(
                [config["python"], config["worker"], "--request", str(request_file)],
                cwd=config.get("cwd") or str(Path(config["worker"]).parent),
                env=environment,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            started = time.monotonic()
            try:
                while process.poll() is None:
                    interrupt()
                    if time.monotonic() - started > timeout:
                        raise TimeoutError("语音处理超时，请缩短台词或源录音")
                    time.sleep(0.1)
                if process.returncode:
                    stream.seek(max(0, stream.tell() - 2500))
                    raise RuntimeError("语音模型执行失败：" + stream.read()[-2500:])
                if not output.is_file():
                    raise RuntimeError("语音模型没有生成输出文件")
                AudioMedia.validate_output(
                    output,
                    # HeartCodec 的完整帧比目标长度最多多出约 80ms。
                    max_duration={
                        "meanvc2": 600.1,
                        "heartmula3": 180.1,
                        "ming3": TTS_MAX_SECONDS + 0.1,
                        "breeze2": TTS_MAX_SECONDS + 0.1,
                        "voxcpm2": TTS_MAX_SECONDS + 0.1,
                    }.get(model, 180),
                    expected_duration=source_duration,
                )
                return output
            finally:
                # 进程组包括 worker 的子进程；仅杀 wrapper 不能保证释放 CUDA。
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=3)
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
