"""优化 API 沿用主应用的登录、同源与 CSRF 守卫。"""

from minimax.prompt_optimizer import OptimizationRequest


def register_prompt_optimization_routes(app, service):
    @app.get("/api/prompts/capabilities")
    def capabilities():
        return service.prompt_optimizer.capabilities()

    @app.post("/api/prompts/optimize")
    def optimize(body: OptimizationRequest):
        return service.prompt_optimizer.optimize(body)
