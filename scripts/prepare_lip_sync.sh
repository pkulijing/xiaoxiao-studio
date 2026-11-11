#!/usr/bin/env bash
# 准备已验证的 SoulX Pro 独立环境及必需权重。
set -euo pipefail
export PATH="${HOME}/.local/bin:${PATH}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
FLASHHEAD_APP="${MAIN_CHECKOUT}/third_party/SoulX-FlashHead"
FLASHHEAD_REVISION="9bc03de06bb0de82cd6bc477804512ae06144bf2"
if [[ ! -d "${FLASHHEAD_APP}" ]]; then
    git clone --no-checkout https://github.com/Soul-AILab/SoulX-FlashHead.git "${FLASHHEAD_APP}"
    git -C "${FLASHHEAD_APP}" checkout --detach "${FLASHHEAD_REVISION}"
fi
if [[ "$(git -C "${FLASHHEAD_APP}" rev-parse HEAD)" != "${FLASHHEAD_REVISION}" ]] ||
   [[ -n "$(git -C "${FLASHHEAD_APP}" status --porcelain --untracked-files=no)" ]]; then
    echo "SoulX 版本不同或源码存在修改，请人工检查：${FLASHHEAD_APP}" >&2
    exit 1
fi
if [[ ! -x "${FLASHHEAD_APP}/.venv/bin/python" ]]; then
    uv venv --python 3.10 "${FLASHHEAD_APP}/.venv"
fi
uv pip install --python "${FLASHHEAD_APP}/.venv/bin/python" \
    -r "${REPO_ROOT}/configs/flashhead-lock.txt" \
    --index-url https://pypi.tuna.tsinghua.edu.cn/simple
cd "${REPO_ROOT}"
uv run python scripts/prepare_swap_models.py --manifest configs/flashhead-models.json
echo "SoulX Pro 准备完成。运行 bash scripts/run_lip_sync.sh"
