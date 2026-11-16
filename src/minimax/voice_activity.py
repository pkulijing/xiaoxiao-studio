"""以样本时钟收句；有界预缓冲、起音确认、静音结束和超长拒绝。"""

import array
import math
import sys
from collections import deque


class VoiceActivity:
    RATE = 16000
    FRAME = 640  # 20ms PCM16

    def __init__(
        self,
        *,
        max_seconds=20,
        silence_seconds=0.6,
        threshold=0.012,
        interrupt_seconds=1.0,
        interrupt_threshold=0.025,
        segment_long=False,
    ):
        self.segment_long = segment_long
        self.maximum = int(max_seconds * self.RATE * 2)
        self.silence_frames = math.ceil(silence_seconds / 0.02)
        self.threshold = threshold
        self.interrupt_frames = math.ceil(interrupt_seconds / 0.02)
        self.interrupt_threshold = interrupt_threshold
        self.reset()

    def reset(self):
        self.pending = b""
        self.preroll = deque(maxlen=max(10, self.interrupt_frames + 7))
        self.candidate = deque(maxlen=self.interrupt_frames)
        self.interrupting = None
        self.gap = 0
        self.audio = bytearray()
        self.segmented = False
        self.started = False
        self.blocked = False
        self.onset = self.silence = self.voiced = 0

    def feed(self, pcm, *, interrupting=False):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or len(pcm) > 65536:
            raise ValueError("音频须为有界PCM16块")
        if not self.started and self.interrupting and self.onset:
            # 回答恰好播完也先完成正在确认的插话，保留同一句的句首。
            interrupting = True
        if not self.started and self.interrupting != interrupting:
            # 切到回答保护期后，不能沿用较低门限积累的起音候选。
            self.interrupting = interrupting
            self.onset = self.gap = 0
            self.candidate.clear()
        self.pending += pcm
        events = []
        while len(self.pending) >= self.FRAME:
            frame, self.pending = self.pending[: self.FRAME], self.pending[self.FRAME :]
            samples = array.array("h", frame)
            if sys.byteorder != "little":
                samples.byteswap()
            rms = math.sqrt(sum(value * value for value in samples) / len(samples)) / 32768
            threshold = (
                self.interrupt_threshold if interrupting and not self.started else self.threshold
            )
            speech = rms >= threshold
            self.silence = 0 if speech else self.silence + 1
            if self.blocked:
                if self.silence >= self.silence_frames:
                    self.blocked = False
                    self.onset = 0
                continue
            if not self.started:
                self.preroll.append(frame)
                if interrupting:
                    if speech:
                        self.onset += 1
                        self.gap = 0
                    elif self.onset:
                        self.onset += 1
                        self.gap += 1
                    if self.gap > 6:
                        self.onset = self.gap = 0
                        self.candidate.clear()
                    self.candidate.append(speech)
                    # 完整1秒确认窗，至少80%帧明显有声；允许不超过120ms音节停顿。
                    confirmed = (
                        self.onset >= self.interrupt_frames
                        and speech
                        and sum(self.candidate) >= math.ceil(self.interrupt_frames * 0.8)
                    )
                else:
                    self.onset = self.onset + 1 if speech else 0
                    confirmed = self.onset >= 3
                if not confirmed:
                    continue
                self.started = True
                self.voiced = sum(self.candidate) if interrupting else 3
                lookback = self.interrupt_frames + 7 if interrupting else 10
                self.audio.extend(b"".join(list(self.preroll)[-lookback:]))
                self.preroll.clear()
                events.append({"type": "speech_start"})
            else:
                self.audio.extend(frame)
                self.voiced += int(speech)
            if self.segment_long and len(self.audio) >= self.maximum and speech:
                events.append(
                    {"type": "utterance", "pcm": bytes(self.audio[: self.maximum]), "final": False}
                )
                self.audio = self.audio[self.maximum :]
                self.voiced = 0
                self.segmented = True
            elif len(self.audio) - self.silence * self.FRAME > self.maximum:
                self.audio.clear()
                self.started = False
                self.blocked = True
                events.append({"type": "too_long"})
            elif self.silence >= self.silence_frames:
                # 收句尾静音只留100ms，避免让ASR多处理600ms静音。
                trim = max(0, self.silence - 5) * self.FRAME
                audio = bytes(self.audio[:-trim] if trim else self.audio)
                if self.voiced >= 8 or (self.segmented and self.voiced):
                    # 只去掉已确认的尾部静音以满足ASR上限；短话语补静音至300ms。
                    excess = max(0, len(audio) - self.maximum)
                    if excess:
                        audio = audio[:-excess]
                    audio = audio.ljust(min(9600, self.maximum), b"\0")
                    events.append(
                        {
                            "type": "utterance",
                            "pcm": audio,
                            **({"final": True} if self.segment_long else {}),
                        }
                    )
                elif self.segmented:
                    events.append({"type": "segment_end"})
                else:
                    events.append({"type": "discard"})
                self.started = False
                self.segmented = False
                self.audio.clear()
                self.onset = self.voiced = 0
                self.gap = 0
                self.candidate.clear()
        return events

    def finish(self):
        """显式停录同样裁去尾静音，并保留分段后不足160ms的尾音。"""
        events = []
        if self.started and self.pending:
            self.audio.extend(self.pending)
            samples = array.array("h", self.pending)
            if sys.byteorder != "little":
                samples.byteswap()
            if any(abs(value) / 32768 >= self.threshold for value in samples):
                self.voiced += 1
                self.silence = 0
        if self.started and self.audio and (self.voiced >= 8 or (self.segmented and self.voiced)):
            trim = max(0, self.silence - 5) * self.FRAME
            audio = bytes(self.audio[:-trim] if trim else self.audio)
            # 上限处的有声样本均已按最大窗口切段，尾静音可以安全裁剪。
            extra = max(0, len(audio) - self.maximum)
            if extra and extra <= self.silence * self.FRAME:
                audio = audio[:-extra]
            while len(audio) > self.maximum:
                events.append({"type": "utterance", "pcm": audio[: self.maximum], "final": False})
                audio = audio[self.maximum :]
            events.append(
                {
                    "type": "utterance",
                    "pcm": audio.ljust(min(9600, self.maximum), b"\0"),
                    "final": True,
                }
            )
        elif self.started and self.segment_long:
            events.append({"type": "segment_end"})
        self.reset()
        return events
