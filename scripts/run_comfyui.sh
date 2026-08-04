#!/usr/bin/env bash
# 启动 ComfyUI 并接上本仓 models/MiniMax-H3/ 下的 H3 权重。
#
# 显存策略：默认不加任何显存 flag，让 ComfyUI 自动按需 offload —— 本机 24 GB 显存
# 装不下 transformer（19.5 GB）+ text encoder（25.3 GB），靠 62 GB 系统内存接住换出的
# 部分。若真 OOM，逐级降档重跑：
#   bash scripts/run_comfyui.sh --normalvram
#   bash scripts/run_comfyui.sh --lowvram
# 所有参数原样透传给 ComfyUI，本脚本不替它重造任何参数语义。

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMFY_DIR="${REPO_ROOT}/third_party/ComfyUI"
VENV_PYTHON="${COMFY_DIR}/.venv/bin/python"
PATHS_CONFIG="${REPO_ROOT}/configs/extra_model_paths.yaml"

if [ ! -x "${VENV_PYTHON}" ]; then
    echo "错误：找不到 ComfyUI 的 venv（${VENV_PYTHON}）" >&2
    echo "请先按 docs/0-跑通首个视频生成/PLAN.md 的步骤 2 安装 ComfyUI。" >&2
    exit 1
fi

if [ ! -f "${PATHS_CONFIG}" ]; then
    echo "错误：找不到权重路径配置（${PATHS_CONFIG}）" >&2
    exit 1
fi

echo ">> ComfyUI  : ${COMFY_DIR}"
echo ">> 权重配置 : ${PATHS_CONFIG}"
echo ">> Web UI   : http://127.0.0.1:8188"

exec "${VENV_PYTHON}" "${COMFY_DIR}/main.py" \
    --extra-model-paths-config "${PATHS_CONFIG}" \
    "$@"
