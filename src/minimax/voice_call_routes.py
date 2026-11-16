"""同源认证WebSocket；有界收发，断连暂停，显式结束释放资源。"""

import asyncio
import hmac
import json
from contextlib import suppress
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect


def register_voice_call_routes(app, service):
    @app.post("/api/voice-calls/{job_id}/end")
    async def end_voice_call(job_id: str):
        return await asyncio.to_thread(service.voice_calls.end_session, job_id)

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
        lease = None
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
                or not isinstance(payload.get("type"), str)
                or payload["type"] not in {"start", "resume"}
                or not isinstance(payload.get("csrf"), str)
                or not hmac.compare_digest(payload["csrf"].encode(), csrf.encode())
                or service.session(token) != csrf
            ):
                raise ValueError("请刷新页面后重新开始通话")
            call, lease = await asyncio.to_thread(service.voice_calls.connect, payload)

            async def deliver():
                while True:
                    try:
                        events = await asyncio.to_thread(call.read_events, lease)
                    except InterruptedError:
                        await socket.close(code=1000)
                        return
                    for event in events:
                        await send(event)
                    if not call.thread.is_alive() and call.events.empty():
                        await socket.close(code=1000)
                        return
                    await asyncio.sleep(0.02)

            sender = asyncio.create_task(deliver())
            credit = 64000
            traffic_credit = 256000
            dropping = False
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
                    if len(data) % 2 or len(data) > 65536:
                        raise ValueError("音频须为有界PCM16块")
                    elapsed = max(0, now - previous)
                    credit = min(64000, credit + elapsed * 32000)
                    # 传输突发与持续洪泛分开处理；跳过过量旧音频仍保持会话。
                    traffic_credit = min(256000, traffic_credit + elapsed * 128000) - len(data)
                    previous = now
                    if traffic_credit < 0:
                        raise ValueError("音频持续超出传输上限，请重新开始通话")
                    if len(data) > credit:
                        if not dropping:
                            await asyncio.to_thread(
                                call.control, {"type": "audio_gap"}, lease=lease
                            )
                        dropping = True
                        continue
                    credit -= len(data)
                    dropping = False
                    await asyncio.to_thread(call.feed, data, lease=lease)
                elif message.get("text") is not None:
                    controls += 1
                    if controls > 100 or len(message["text"].encode()) > 8192:
                        raise ValueError("通话控制消息过多或过大")
                    value = json.loads(message["text"])
                    if not isinstance(value, dict):
                        raise ValueError("通话操作格式无效")
                    await asyncio.to_thread(call.control, value, lease=lease)
                    if value.get("type") in {"end", "detach"}:
                        return
            await sender
        except (ValueError, KeyError, InterruptedError, TimeoutError) as exc:
            if call:
                await asyncio.to_thread(call.end, lease=lease)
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
                await asyncio.to_thread(call.detach, lease)
                if call.stop.is_set():
                    await asyncio.to_thread(call.runner.close)
                    await asyncio.to_thread(call.wait)
