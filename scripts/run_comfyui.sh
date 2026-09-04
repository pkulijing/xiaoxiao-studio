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

# 路径解析下沉到 _paths.sh：ComfyUI 与权重取主 checkout，配置取当前树。
# 这样从任一 worktree 跑都能起得来，且改的是哪棵树的配置就用哪棵树的。
# shellcheck source=scripts/_paths.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"

VENV_PYTHON="${COMFY_DIR}/.venv/bin/python"

if [ ! -x "${VENV_PYTHON}" ]; then
    echo "错误：找不到 ComfyUI 的 venv（${VENV_PYTHON}）" >&2
    echo "ComfyUI 是外部应用，只装在主 checkout；请按 docs/0-跑通首个视频生成/PLAN.md 的步骤 2 安装。" >&2
    exit 1
fi

if [ ! -f "${PATHS_CONFIG}" ]; then
    echo "错误：找不到权重路径配置（${PATHS_CONFIG}）" >&2
    exit 1
fi

# 把本仓工作流接进侧栏。接不上不致命 —— ComfyUI 照常起，只是侧栏里没有那一组，
# 故用 if 收下非零退出码而不是让 set -e 掀掉整个启动。
if bash "${REPO_ROOT}/scripts/link_workflows.sh" "${WORKFLOWS_DIR}" "${COMFY_USER_WORKFLOWS}"; then
    WORKFLOWS_NOTE="${WORKFLOWS_DIR} → 侧栏 minimax/"
else
    WORKFLOWS_NOTE="接入失败，侧栏里不会有 minimax/ 分组（原因见上方错误）"
fi

# 这四行不是装饰：排查「权重在磁盘上、下拉框却看不见」时，缺的正是
# 「这个进程到底在读哪棵树的配置」这一眼。
echo ">> ComfyUI  : ${COMFY_DIR}"
echo ">> 权重配置 : ${PATHS_CONFIG}"
echo ">> 权重目录 : ${MODELS_ROOT}"
echo ">> 工作流   : ${WORKFLOWS_NOTE}"
echo ">> Web UI   : http://127.0.0.1:8188"

exec "${VENV_PYTHON}" "${COMFY_DIR}/main.py" \
    --extra-model-paths-config "${PATHS_CONFIG}" \
    "$@"
