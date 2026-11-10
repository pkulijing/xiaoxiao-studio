#!/usr/bin/env bash
# 准备固定版本 MuseTalk 独立环境，保留现有应用及损坏模型以供人工检查。
set -euo pipefail
export PATH="${HOME}/.local/bin:${PATH}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
MUSETALK_APP="${MAIN_CHECKOUT}/third_party/MuseTalk"
MUSETALK_MODELS="${MAIN_CHECKOUT}/models/MuseTalk"
MUSETALK_REVISION="0a89dec45a0192b824e3cf4daf96c239440c5ed8"

if [[ ! -d "${MUSETALK_APP}" ]]; then
    git clone --no-checkout https://github.com/TMElyralab/MuseTalk.git "${MUSETALK_APP}"
    git -C "${MUSETALK_APP}" checkout --detach "${MUSETALK_REVISION}"
fi
if [[ "$(git -C "${MUSETALK_APP}" rev-parse HEAD)" != "${MUSETALK_REVISION}" ]] ||
   [[ -n "$(git -C "${MUSETALK_APP}" status --porcelain --untracked-files=no)" ]]; then
    echo "MuseTalk 版本不同或源码存在修改，请人工检查：${MUSETALK_APP}" >&2
    exit 1
fi
if [[ ! -x "${MUSETALK_APP}/.venv/bin/python" ]]; then
    uv venv --python 3.10 "${MUSETALK_APP}/.venv"
fi
uv --config-file "${REPO_ROOT}/configs/musetalk-uv.toml" pip install \
    --python "${MUSETALK_APP}/.venv/bin/python" -r "${REPO_ROOT}/configs/musetalk-lock.txt"
mkdir -p "${MUSETALK_MODELS}/face-parse-bisent"
if [[ ! -f "${MUSETALK_MODELS}/face-parse-bisent/79999_iter.pth" ]]; then
    "${MUSETALK_APP}/.venv/bin/gdown" \
        'https://drive.google.com/uc?id=154JgKpzCPW82qINcVieuPH3fZ2e0P812' \
        -O "${MUSETALK_MODELS}/face-parse-bisent/79999_iter.pth"
fi
cd "${REPO_ROOT}"
uv run python scripts/prepare_swap_models.py --manifest configs/musetalk-models.json
# 官方多个模块把 models 写死为相对路径；只连接目录，不复制权重、不改外部源码。
if [[ -e "${MUSETALK_APP}/models" || -L "${MUSETALK_APP}/models" ]]; then
    if [[ "$(realpath "${MUSETALK_APP}/models")" != "${MUSETALK_MODELS}" ]]; then
        echo "MuseTalk 已有另一个模型目录，拒绝覆盖：${MUSETALK_APP}/models" >&2
        exit 1
    fi
else
    ln -s "${MUSETALK_MODELS}" "${MUSETALK_APP}/models"
fi
echo "MuseTalk 环境与权重准备完成。运行 bash scripts/run_lip_sync.sh"
