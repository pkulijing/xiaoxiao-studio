"""同源认证WebSocket；有界收发及断连后关闭整个通话。"""

import asyncio
import hmac
import json
import queue
from contextlib import suppress
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect


def register_voice_call_routes(app, service):
    @app.websocket("/api/voice-calls/ws")
    async def voice_socket(socket: WebSocket):
        token = socket.cookies.get("mobile_session")
        csrf = service.session(token)
        origin = urlsplit(socket.headers.get("origin", ""))
        if (
            not csrf
            or origin.scheme not in {"http", "https"}
            or origin.netloc != socket.headers.get("host")
        ):
            await socket.close(code=1008)
            return
        await socket.accept()
        call = None
        sender = None

        async def send(event):
            await asyncio.wait_for(socket.send_json(event), timeout=3)

        try:
            message = await asyncio.wait_for(socket.receive(), timeout=10)
            raw = message.get("text", "")
            if not raw or len(raw.encode()) > 16384:
                raise ValueError("通话配置过大或格式无效")
            payload = json.loads(raw)
            if (
                not isinstance(payload, dict)
                or payload.get("type") != "start"
                or not isinstance(payload.get("csrf"), str)
                or not hmac.compare_digest(payload["csrf"].encode(), csrf.encode())
                or service.session(token) != csrf
            ):
                raise ValueError("请刷新页面后重新开始通话")
            call = await asyncio.to_thread(service.voice_calls.start, payload)

            async def deliver():
                while True:
                    count = 0
                    while count < 32:
                        try:
                            event = call.events.get_nowait()
                        except queue.Empty:
                            break
                        await send(event)
                        count += 1
                    if not call.thread.is_alive() and call.events.empty():
                        await socket.close(code=1000)
                        return
                    await asyncio.sleep(0.02)

            sender = asyncio.create_task(deliver())
            credit = 64000
            previous = service.config.monotonic()
            authenticated_at = previous
            controls = 0
            while not sender.done():
                try:
                    message = await asyncio.wait_for(socket.receive(), timeout=0.5)
                except TimeoutError:
                    message = {}
                now = service.config.monotonic()
                if now - authenticated_at >= 1:
                    if not service.session(token):
                        raise ValueError("登录已失效，请重新登录")
                    authenticated_at, controls = now, 0
                if message.get("type") == "websocket.disconnect":
                    return
                if "bytes" in message and message["bytes"] is not None:
                    data = message["bytes"]
                    credit = min(64000, credit + max(0, now - previous) * 32000) - len(data)
                    previous = now
                    if credit < 0:
                        raise ValueError("音频发送过快，请重新开始通话")
                    call.feed(data)
                elif message.get("text") is not None:
                    controls += 1
                    if controls > 100 or len(message["text"].encode()) > 8192:
                        raise ValueError("通话控制消息过多或过大")
                    value = json.loads(message["text"])
                    if not isinstance(value, dict):
                        raise ValueError("通话操作格式无效")
                    call.control(value)
                    if value.get("type") == "end":
                        return
            await sender
        except (ValueError, KeyError, InterruptedError, TimeoutError) as exc:
            with suppress(RuntimeError, WebSocketDisconnect, TimeoutError):
                await send({"type": "error", "message": str(exc)[:500], "fatal": True})
                await socket.close(code=1008)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if sender:
                sender.cancel()
                with suppress(
                    asyncio.CancelledError, RuntimeError, WebSocketDisconnect, TimeoutError
                ):
                    await sender
            if call:
                call.end()
                await asyncio.to_thread(call.runner.close)
                await asyncio.to_thread(call.wait)
