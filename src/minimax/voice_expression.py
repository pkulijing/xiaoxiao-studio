"""将一次流式回答拆成固定语气与可朗读台词，控制内容不进入声音。"""

from contextlib import closing, nullcontext

DEFAULT_DELIVERY = "自然、平稳地说话。"
VOCAL_TAGS = ("[笑]", "[叹气]", "[咳嗽]", "[清嗓子]")
VOICE_OUTPUT_PROMPT = (
    "\n本次是语音电话。第一段正文必须先输出且只输出一次 <voice>简短中文语气指令</voice>，"
    "随后直接输出台词。语气指令最多60字，只描述能听见的语气、情绪、语速、音量；"
    "一次回答保持一个主要语气，下次回答可根据对话改变。默认自然平稳，强烈情绪只在合适时使用。"
    "台词不要包含括号、星号内的动作、表情或心理描写，也不要写旁白。"
    "需要真正发声时，本轮最多使用一个标签，且只能选 [笑]、[叹气]、[咳嗽]、[清嗓子]。"
    "例如：<voice>轻声，略显失落，语速稍慢。</voice>[叹气]好吧，那我们下次再聊。"
    "如果调用图片工具，工具参数仍遵循原schema；若调用前已经输出语气头，后续正文不要重复。"
)


class SpeechFilter:
    """跨片段保留括号、星号及控制块状态；仅白名单发声可作为原子片段输出。"""

    pairs = {"(": ")", "（": "）", "[": "]", "【": "】"}
    events = {
        "笑": "[笑]",
        "叹气": "[叹气]",
        "咳嗽": "[咳嗽]",
        "清嗓子": "[清嗓子]",
        "laugh": "[笑]",
        "sigh": "[叹气]",
        "cough": "[咳嗽]",
        "clears throat": "[清嗓子]",
    }

    def __init__(self):
        self.brackets = []
        self.annotation = ""
        self.stars = self.star_run = False
        self.tag = None
        self.xml_depth = 0
        self.event_used = False

    def feed(self, text):
        output = []
        for char in text:
            if self.tag is not None:
                self.tag += char
                if char == ">":
                    tag = self.tag[1:-1].strip()
                    if tag.startswith("/"):
                        self.xml_depth = max(0, self.xml_depth - 1)
                    elif not tag.endswith("/"):
                        self.xml_depth += 1
                    self.tag = None
                continue
            if self.brackets:
                if char in self.pairs:
                    self.brackets.append(self.pairs[char])
                elif char == self.brackets[-1]:
                    self.brackets.pop()
                    if not self.brackets:
                        event = self.events.get(self.annotation.strip().lower())
                        if event and not self.event_used:
                            output.append(event)
                            self.event_used = True
                        self.annotation = ""
                        continue
                # 嵌套或长描写不会被误认成简单发声标签。
                self.annotation += char
                continue
            if char == "<":
                self.tag = "<"
                continue
            if self.xml_depth:
                continue
            if char == "*":
                if not self.star_run:
                    self.stars = not self.stars
                self.star_run = True
                continue
            self.star_run = False
            if self.stars:
                continue
            if char in self.pairs:
                self.brackets.append(self.pairs[char])
                continue
            if char not in self.pairs.values():
                output.append(char)
        return "".join(output)


class VoiceExpression:
    def __init__(self):
        self.delivery = None

    def fragments(self, source):
        pending, total = "", 0
        speech = SpeechFilter()
        # 关闭解析器时也关闭上游网络流；测试/调用方也可传普通 iterable。
        iterator = iter(source)
        with closing(iterator) if hasattr(iterator, "close") else nullcontext(iterator):
            for fragment in iterator:
                if not isinstance(fragment, str):
                    raise ValueError("语音回复片段须为字符串")
                total += len(fragment)
                if total > 2000:
                    raise ValueError("语音回复原始长度超出限制")
                if self.delivery is None:
                    pending = (pending + fragment).lstrip()
                    if "<voice>".startswith(pending):
                        continue
                    if pending.startswith("<voice>"):
                        end = pending.find("</voice>")
                        if end == -1:
                            if len(pending) > len("<voice>") + 120 + len("</voice>"):
                                raise ValueError("语气指令长度无效")
                            continue
                        value = pending[len("<voice>") : end].strip()
                        if not value or len(value) > 120 or any(c in value for c in "<>[]\n\r"):
                            raise ValueError("语气指令格式或长度无效")
                        self.delivery = value
                        fragment = pending[end + len("</voice>") :]
                    else:
                        self.delivery = DEFAULT_DELIVERY
                        fragment = pending
                    pending = ""
                if clean := speech.feed(fragment):
                    yield clean
            if self.delivery is None:
                if pending:
                    raise ValueError("语气指令未完整结束")
                self.delivery = DEFAULT_DELIVERY
