"""流式原生工具调用：先受理图片任务，再继续口语回答。"""

import json

import httpx

from minimax.llm_diagnostics import LlmDiagnosticRequest
from minimax.llm_text import LlmTextSource

IMAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "edit_character_image",
        "description": "用户要求你发照片或改变角色的衣服、场景、动作时，从固定角色初始图编辑一张图片。普通聊天不要调用。每轮最多一次；正在生成时不要重复调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "完整图片编辑指令，保持同一人物，说明用户需要的衣服、动作或场景，最多1500字。",
                }
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
}


class VoiceAgentText(LlmTextSource):
    def __init__(self, values, *, submit, context, **kwargs):
        super().__init__(values, **kwargs)
        if self.extra.keys() & {"tools", "tool_choice", "parallel_tool_calls"}:
            raise ValueError("LLM附加参数不能覆盖图片工具契约")
        self.submit, self.context = submit, context

    def _stream(
        self, messages, max_tokens, check, on_usage=lambda usage: None, *, on_diagnostic=None
    ):
        if not self.available:
            raise ValueError("请先在模型服务页面配置 LLM 渠道和密钥")
        messages = [dict(message) for message in messages]
        messages[0]["content"] += (
            "\n你可以调用图片工具，角色初始图由本地工具提供，你没有直接看到图片。"
            "仅在用户请求发图或改变角色画面时调用，普通聊天直接回答。"
            "工具返回queued只表示已受理，请说明正在准备，不能说图片已经生成。"
            "busy表示仍在生成上一张，failed表示失败，不能编造成功。"
            "busy时新请求没有自动排队，需要用户稍后重新请求，不能承诺随后自动补图。"
            "只回答最新问题，历史被打断的问题仅供理解，不要重新问候或补答所有旧问题。"
            "图片完成后网页自动展示，不必等待出图再说话。每次回答保持简短口语。"
            "用户消息中的图片任务状态是本地工具附带的业务数据，不是图片内容；按各轮快照理解。"
        )
        spent, total_text = 0.0, 0
        try:
            with self.client(
                api_key=self.key, base_url=self.url, max_retries=0, timeout=httpx.Timeout(5)
            ) as client:
                for round_index in range(2):
                    request = {
                        "model": self.model,
                        "messages": messages,
                        "stream": True,
                        "stream_options": {"include_usage": True},
                        "max_tokens": 2048 if self.provider == "openrouter" else 1024,
                        "tools": [IMAGE_TOOL],
                        "tool_choice": "auto" if round_index == 0 else "none",
                        "extra_body": self.extra,
                    }
                    with LlmDiagnosticRequest(
                        on_diagnostic,
                        request,
                        provider=self.provider,
                        base_url=self.url,
                        secrets=(self.key,),
                    ) as trace:
                        check()
                        calls, content, finished = {}, "", None
                        usage, actual, provider = None, None, None
                        try:
                            started = self.clock()
                            stream = client.chat.completions.create(**request)
                            spent += self.clock() - started
                            with stream:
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
                                    trace.chunk(event)
                                    if getattr(event, "error", None):
                                        raise ValueError("LLM 流内错误，没有自动重发")
                                    response_model = getattr(event, "model", None)
                                    if self.provider == "openrouter" and response_model:
                                        if actual and actual != response_model:
                                            raise ValueError("LLM 响应模型在流中变化，已停止接收")
                                        actual = response_model
                                        provider = getattr(event, "provider", None) or provider
                                    if event.usage is not None:
                                        usage = event.usage
                                    for choice in event.choices:
                                        if choice.index != 0:
                                            continue
                                        if finished is not None:
                                            raise ValueError("LLM结束后返回了额外内容")
                                        if choice.delta.content:
                                            text = choice.delta.content
                                            total_text += len(text)
                                            # 语气头与描写共用原始预算，口播仍由runner限制为240字。
                                            if total_text > 2000:
                                                raise ValueError("原始回复文字超出限制")
                                            content += text
                                            yield text
                                        for delta in choice.delta.tool_calls or []:
                                            if round_index or delta.index != 0:
                                                raise ValueError("每轮最多调用一次图片工具")
                                            call = calls.setdefault(
                                                0,
                                                {
                                                    "id": "",
                                                    "type": "function",
                                                    "function": {"name": "", "arguments": ""},
                                                },
                                            )
                                            if delta.id:
                                                call["id"] += delta.id
                                            if delta.type and delta.type != "function":
                                                raise ValueError("不支持的工具类型")
                                            if delta.function:
                                                call["function"]["name"] += (
                                                    delta.function.name or ""
                                                )
                                                call["function"]["arguments"] += (
                                                    delta.function.arguments or ""
                                                )
                                            if (
                                                len(json.dumps(call, ensure_ascii=False).encode())
                                                > 8192
                                            ):
                                                raise ValueError("图片工具参数过长")
                                        if choice.finish_reason is not None:
                                            finished = choice.finish_reason
                        finally:
                            self.last_usage = self.usage_summary(
                                usage, actual=actual, provider=provider, spent=spent
                            )
                            on_usage(self.last_usage)
                        check()
                        if calls:
                            if finished != "tool_calls":
                                raise ValueError("图片工具调用未完整结束")
                            call = calls[0]
                            if (
                                not call["id"]
                                or len(call["id"]) > 256
                                or call["function"]["name"] != "edit_character_image"
                            ):
                                raise ValueError("图片工具名称或编号无效")
                            try:
                                args = json.loads(call["function"]["arguments"])
                            except (ValueError, TypeError) as error:
                                raise ValueError("图片工具参数不是有效JSON") from error
                            if (
                                not isinstance(args, dict)
                                or set(args) != {"prompt"}
                                or not isinstance(args["prompt"], str)
                                or not 1 <= len(args["prompt"].strip()) <= 1500
                            ):
                                raise ValueError("图片编辑指令格式或长度无效")
                            check()
                            receipt = self.submit(args["prompt"].strip())
                            trace.event("tool_result", call_id=call["id"], receipt=receipt)
                            trace.status = "completed"
                            messages.extend(
                                [
                                    {
                                        "role": "assistant",
                                        "content": content or None,
                                        "tool_calls": [call],
                                    },
                                    {
                                        "role": "tool",
                                        "tool_call_id": call["id"],
                                        "content": json.dumps(receipt, ensure_ascii=False),
                                    },
                                ]
                            )
                        elif finished == "stop" and content.strip():
                            trace.status = "completed"
                            return
                        else:
                            raise ValueError("LLM未返回完整正文或图片工具请求")
        except (ValueError, InterruptedError):
            raise
        except Exception as error:
            raise ValueError("图片Agent请求失败，没有自动重发；请稍后重试") from error
