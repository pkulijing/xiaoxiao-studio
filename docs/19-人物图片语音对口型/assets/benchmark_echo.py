"""EchoMimic 官方 Flash 入口的单卡对照：使用原生低内存加载和 CPU offload。"""

import argparse
import json
import resource
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args, native_args = parser.parse_known_args()
    import os

    os.chdir(args.app)
    sys.path.insert(0, str(args.app))
    started = time.perf_counter()
    import torch
    from diffusers.models import modeling_utils
    from diffusers.models.model_loading_utils import load_model_dict_into_meta

    # 上游仍从旧模块路径导入；函数参数已核对，只重导出同一个官方实现。
    modeling_utils.load_model_dict_into_meta = load_model_dict_into_meta
    import infer_flash as native

    original_loader = native.WanTransformer.from_pretrained

    def load_transformer(*positional, **kwargs):
        # 基础模型缺少音频层；其后完整 Flash 权重会覆盖，不能遗留 meta 参数。
        kwargs["low_cpu_mem_usage"] = False
        return original_loader(*positional, **kwargs)

    native.WanTransformer.from_pretrained = load_transformer
    original_pipeline = native.WanFunInpaintAudioPipeline

    class OffloadedPipeline(original_pipeline):
        def to(self, *positional, **kwargs):
            device = kwargs.get("device", positional[0] if positional else None)
            if device is not None and str(device).startswith("cuda"):
                if not getattr(self, "_benchmark_offload", False):
                    self._benchmark_offload = True
                    self.enable_model_cpu_offload(gpu_id=0)
                return self
            return super().to(*positional, **kwargs)

    native.WanFunInpaintAudioPipeline = OffloadedPipeline
    sys.argv = [str(args.app / "infer_flash.py"), *native_args]
    report = {"arguments": native_args, "cpu_offload": True, "status": "running"}
    try:
        native.main()
        report["status"] = "completed"
    except Exception as error:
        report.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        report.update(
            total_seconds=time.perf_counter() - started,
            peak_allocated_bytes=torch.cuda.max_memory_allocated(),
            max_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
        )
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
