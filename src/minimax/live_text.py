"""有界、惰性的流式分句，保留尚未结束的词和尾句。"""

import re


def sentences(fragments, *, minimum=24, maximum=100, limit=8000, clauses=False, protected=()):
    if not 1 <= minimum <= maximum <= limit:
        raise ValueError("分句长度无效")
    buffer, total = "", 0
    for fragment in fragments:
        if not isinstance(fragment, str):
            raise ValueError("文本流片段须为字符串")
        total += len(fragment)
        if total > limit:
            raise ValueError(f"本次口播文字不能超过{limit}字")
        buffer += fragment
        while buffer:
            boundary = next(
                (
                    m.end()
                    for m in re.finditer(
                        r"[，,。！？!?；;\n]|\.(?=\s)" if clauses else r"[。！？!?；;\n]|\.(?=\s)",
                        buffer,
                    )
                    if minimum <= m.end() <= maximum
                ),
                None,
            )
            if boundary is None:
                if len(buffer) <= maximum:
                    break
                boundary = maximum
                if (
                    buffer[boundary - 1].isascii()
                    and buffer[boundary - 1].isalnum()
                    and buffer[boundary].isascii()
                    and buffer[boundary].isalnum()
                ):
                    while (
                        boundary
                        and buffer[boundary - 1].isascii()
                        and buffer[boundary - 1].isalnum()
                    ):
                        boundary -= 1
                    if not boundary:
                        raise ValueError("单个英文词过长，请拆分文本")
            for atom in protected:
                start = buffer.rfind(atom, 0, boundary + len(atom))
                if start >= 0 and start < boundary < start + len(atom):
                    boundary = start or start + len(atom)
            text, buffer = buffer[:boundary].strip(), buffer[boundary:].lstrip()
            if text:
                yield text
    if buffer.strip():
        yield buffer.strip()
