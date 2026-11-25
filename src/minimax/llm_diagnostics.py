"""记录 SDK 可见的请求与流事件；诊断失败不改变生成流程。"""

from contextlib import suppress
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

_OMITTED = {
    "authorization",
    "proxy-authorization",
    "api_key",
    "apikey",
    "password",
    "secret",
    "access_token",
    "refresh_token",
    "cookie",
    "set-cookie",
    "headers",
    "reasoning",
    "reasoning_content",
    "reasoning_details",
    "thinking",
    "thinking_content",
}


def diagnostic_value(value, secrets=()):
    if isinstance(value, dict):
        return {
            key: diagnostic_value(item, secrets)
            for key, item in value.items()
            if key.lower() not in _OMITTED
        }
    if isinstance(value, (list, tuple)):
        return [diagnostic_value(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
    return value


class LlmDiagnosticRequest:
    def __init__(self, callback, request, *, provider, base_url, secrets=()):
        self.callback, self.secrets = callback, secrets
        self.request_id = uuid4().hex
        self.status, self.error = "incomplete", None
        self.request, self.provider, self.base_url = request, provider, base_url

    def event(self, kind, **values):
        if self.callback is None:
            return
        # 回调由通话层负责提供可发现的持久化失败状态。
        with suppress(Exception):
            self.callback(
                diagnostic_value(
                    {"kind": kind, "request_id": self.request_id, **values}, self.secrets
                )
            )

    def chunk(self, chunk):
        if self.callback is not None:
            self.event("chunk", chunk=chunk.model_dump(mode="json", exclude_none=True))

    def __enter__(self):
        parsed = urlsplit(self.base_url)
        base_url = urlunsplit((parsed.scheme, parsed.netloc.split("@")[-1], parsed.path, "", ""))
        request = dict(self.request)
        request.update(request.pop("extra_body", {}) or {})
        self.event("request", request=request, provider=self.provider, base_url=base_url)
        return self

    def failed(self, error):
        self.status = "interrupted" if isinstance(error, InterruptedError) else "error"
        # 不记录异常原文：SDK异常可能包含请求/认证信息。
        self.error = {"type": type(error).__name__}
        body = getattr(error, "body", None)
        if isinstance(body, (dict, list, str)):
            self.error["body"] = body
        for key in ("status_code", "request_id"):
            value = getattr(error, key, None)
            if isinstance(value, (str, int)):
                self.error[key] = value

    def __exit__(self, kind, error, traceback):
        if isinstance(error, GeneratorExit):
            self.status = "closed"
        elif error is not None and self.error is None:
            self.failed(error)
        self.event("end", status=self.status, error=self.error)
