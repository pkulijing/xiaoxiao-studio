#!/usr/bin/env bash
# 固定 ReActor 节点版本，冻结 ComfyUI 既有依赖，交给 uv 原生 resolver 补依赖。
# 版本不符或用户有修改时拒绝继续，避免覆盖用户文件或升级既有 torch。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/_paths.sh"
REACTOR_DIR="${COMFY_DIR}/custom_nodes/ComfyUI-ReActor"
REACTOR_COMMIT="0763f707e3f791323f2e7450d100a25860df546c"
COMFY_PYTHON="${COMFY_DIR}/.venv/bin/python"

if [ ! -x "${COMFY_PYTHON}" ]; then
    echo "错误：缺少 ComfyUI 虚拟环境，请先完成基础安装：${COMFY_PYTHON}" >&2
    exit 1
fi

if [ -e "${REACTOR_DIR}" ] || [ -L "${REACTOR_DIR}" ]; then
    if [ ! -d "${REACTOR_DIR}/.git" ] && [ ! -f "${REACTOR_DIR}/.git" ]; then
        echo "错误：ReActor 目录已存在但不是 git checkout，拒绝覆盖：${REACTOR_DIR}" >&2
        exit 1
    fi
    ACTUAL_COMMIT="$(git -C "${REACTOR_DIR}" rev-parse HEAD)"
    if [ "${ACTUAL_COMMIT}" != "${REACTOR_COMMIT}" ]; then
        echo "错误：ReActor 版本不符（${ACTUAL_COMMIT}），请人工处理；要求 ${REACTOR_COMMIT}" >&2
        exit 1
    fi
    if [ -n "$(git -C "${REACTOR_DIR}" status --porcelain)" ]; then
        echo "错误：ReActor 工作区有修改，拒绝覆盖：${REACTOR_DIR}" >&2
        exit 1
    fi
else
    mkdir -p "${COMFY_DIR}/custom_nodes"
    git clone https://github.com/Gourieff/ComfyUI-ReActor.git "${REACTOR_DIR}"
    git -C "${REACTOR_DIR}" checkout --detach "${REACTOR_COMMIT}"
fi

SWAP_CONSTRAINTS="$(mktemp "${TMPDIR:-/tmp}/reactor-constraints.XXXXXX")"
trap 'rm -f "${SWAP_CONSTRAINTS}"' EXIT
uv pip freeze --python "${COMFY_PYTHON}" > "${SWAP_CONSTRAINTS}"
uv pip install --python "${COMFY_PYTHON}" \
    -r "${REPO_ROOT}/configs/reactor-requirements.txt" -c "${SWAP_CONSTRAINTS}"
echo "ReActor 节点与依赖准备完成。"
