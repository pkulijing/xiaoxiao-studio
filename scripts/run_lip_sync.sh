#!/usr/bin/env bash
# 使用 SoulX 独立环境运行操作页，参数原样透传。
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
PYTHON="${MAIN_CHECKOUT}/third_party/SoulX-FlashHead/.venv/bin/python"
if [[ ! -x "${PYTHON}" ]]; then
    echo "SoulX 环境尚未准备，请先查看 docs/19-人物图片语音对口型/使用说明.md" >&2
    exit 1
fi
exec "${PYTHON}" "${REPO_ROOT}/scripts/lip_sync.py" --serve "$@"
