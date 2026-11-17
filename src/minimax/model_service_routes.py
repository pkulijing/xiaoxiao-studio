"""模型服务使用主站登录、同源和 CSRF；密钥输入不经过回显型 schema。"""

from fastapi import Request
from starlette.concurrency import run_in_threadpool


def register_model_service_routes(app, service):
    models = service.model_services

    async def body(request):
        try:
            value = await request.json()
        except (ValueError, UnicodeError):
            raise ValueError("请求正文须为 JSON 对象") from None
        if not isinstance(value, dict):
            raise ValueError("请求正文须为 JSON 对象")
        return value

    @app.get("/api/model-services")
    def status(origin: str = "user"):
        return models.status(origin=origin)

    @app.post("/api/model-services/settings")
    async def save(request: Request):
        value = await body(request)
        return {"settings": await run_in_threadpool(models.save_settings, value)}

    @app.post("/api/model-services/refresh")
    def refresh():
        return {"catalogue": models.refresh()}

    @app.post("/api/model-services/check")
    def check():
        return models.check_connection()

    @app.post("/api/model-services/try")
    async def trial(request: Request):
        value = await body(request)
        if value.keys() - {"prompt", "model", "route"}:
            raise ValueError("试用字段无效")
        return await run_in_threadpool(
            models.try_model,
            value.get("prompt"),
            model=value.get("model"),
            route=value.get("route", "language"),
        )
