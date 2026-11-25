"""调用固定版本的Breeze续接实现，只管理单个回答的状态生命周期。"""

import importlib.util
import sys
from functools import cache
from importlib import import_module
from pathlib import Path


@cache
def native_runtime():
    folder = Path(__file__).parent / "vendor/breeze_continuation"

    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    # 配套模板也原样来自同一提交；仅向本独立worker进程补入原生追加入口。
    helpers = load("breeze_infer.continuation_templates", folder / "templates.py")
    templates = import_module("breeze_infer.templates")
    templates.prepare_continuation_text_inputs = helpers.prepare_continuation_text_inputs
    templates.prepare_continuation_cfg_text_inputs = helpers.prepare_continuation_cfg_text_inputs
    return load("breeze_continuation_native", folder / "continuation_streaming.py")


class BreezeContinuation:
    def __init__(self, runtime, *, factory=None):
        self.native = (factory or native_runtime().ContinuationStreamingRuntime)(runtime)
        self.state = self.turn = None

    def continuing(self, turn):
        return self.state is not None and self.turn == turn

    def close(self):
        state, self.state = self.state, None
        self.turn = None
        if state is not None:
            self.native.close(state)

    def has_capacity(self, text):
        """预留完整单段解码预算，在写出下一段音频之前判断是否需要换会话。"""
        if self.state is None:
            return True
        try:
            self.native.preflight_continue(
                self.state,
                text,
                estimated_audio_frames=max(
                    self.native.runtime.config.max_new_tokens, len(text) * 8
                ),
            )
        except native_runtime().ContinuationContextError:
            return False
        return True

    def stream(self, turn, text, inputs, seed):
        try:
            if not self.continuing(turn):
                self.close()
                self.state = self.native.new_session(turn, inputs)
                self.turn = turn
            options = {"estimated_audio_frames": len(text) * 8}
            if self.state.chunk_index == 0:
                yield from self.native.iter_start(self.state, inputs, seed=seed, **options)
            else:
                yield from self.native.iter_continue(self.state, text, **options)
        except BaseException:
            self.close()
            raise
