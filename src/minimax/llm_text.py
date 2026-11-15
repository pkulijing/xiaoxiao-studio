"""显式服务端配置的Chat Completions文本流；不猜测供应商、模型或密钥。"""

import json
import time
from urllib.parse import urlsplit

import httpx
from openai import OpenAI


class LlmTextSource:
    def __init__(self, values, *, client=OpenAI, clock=time.monotonic):
        self.url = values.get("LIVE_LLM_BASE_URL") or ""
        self.model = values.get("LIVE_LLM_MODEL") or ""
        self.key = values.get("LIVE_LLM_API_KEY") or ""
        self.extra = json.loads(values.get("LIVE_LLM_EXTRA_BODY") or "{}")
        if not isinstance(self.extra, dict) or self.extra.keys() & {
            "model",
            "messages",
            "stream",
            "n",
        }:
            raise ValueError("LLM附加参数不能覆盖模型、消息或流式契约")
        self.client, self.clock = client, clock

    @property
    def available(self):
        parsed = urlsplit(self.url)
        return bool(
            parsed.scheme in {"http", "https"} and parsed.netloc and self.model and self.key
        )

    def fragments(self, prompt, *, check=lambda: None):
        if not self.available:
            raise ValueError("请先在服务端配置LLM地址、模型和密钥")
        completed, content, spent = False, False, 0
        try:
            with self.client(
                api_key=self.key, base_url=self.url, max_retries=0, timeout=httpx.Timeout(5)
            ) as client:
                started = self.clock()
                with client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {
                            "role": "system",
                            "content": "请直接给出适合朗读的口播正文。使用短句和自然标点，不输出标题、Markdown、舞台指令或思考过程。",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    stream=True,
                    max_tokens=2048,
                    extra_body=self.extra,
                ) as stream:
                    spent += self.clock() - started
                    iterator = iter(stream)
                    while True:
                        check()
                        started = self.clock()
                        try:
                            event = next(iterator)
                        except StopIteration:
                            break
                        spent += self.clock() - started
                        if spent > 60:
                            raise ValueError("LLM网络等待超过60秒预算")
                        for choice in event.choices:
                            if choice.index != 0:
                                continue
                            if choice.delta.content:
                                content = True
                                yield choice.delta.content
                            if choice.finish_reason is not None:
                                if choice.finish_reason != "stop":
                                    raise ValueError("LLM正文未正常结束，已完成片段保留")
                                completed = True
            if not completed or not content:
                raise ValueError("LLM未返回完整正文，已完成片段保留")
        except (ValueError, InterruptedError):
            raise
        except Exception as error:
            raise ValueError("LLM请求失败，请检查服务端配置或稍后重试；没有自动重发") from error
