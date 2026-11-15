"""PCM16音频跨句累积，不在每句话末尾插入模型窗口填充。"""


class PcmChunks:
    def __init__(self, *, frames, sample_rate=16000, fps=25):
        if type(frames) is not int or frames < 1 or sample_rate % fps:
            raise ValueError("音频窗口时钟无效")
        self.size = frames * sample_rate // fps * 2
        self.pending = b""
        self.closed = False

    def feed(self, data, *, final=False):
        if self.closed or not isinstance(data, bytes) or len(data) % 2:
            raise ValueError("PCM16流已结束或样本格式无效")
        self.pending += data
        while len(self.pending) >= self.size:
            chunk, self.pending = self.pending[: self.size], self.pending[self.size :]
            yield chunk, self.size // 2
        if final:
            self.closed = True
            if self.pending:
                yield self.pending.ljust(self.size, b"\0"), len(self.pending) // 2
                self.pending = b""
