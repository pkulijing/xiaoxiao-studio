#!/usr/bin/env bash
# 同源托管手机页面；推理继续使用现有 ComfyUI 实例。
set -euo pipefail
export PATH="${HOME}/.local/bin:${PATH}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
cd "${REPO_ROOT}"
if [ ! -d frontend/node_modules ]; then
    (cd frontend && npm ci)
fi
(cd frontend && npm run build)
# 入口只初始化缺少的口令，不覆盖现有配置，所有参数交给应用解析。
exec uv run python -m minimax.mobile_launcher "$@"
