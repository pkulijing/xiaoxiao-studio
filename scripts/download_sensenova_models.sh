#!/usr/bin/env bash
# 使用 ModelScope 原生断点续传与校验下载 ComfyUI 所需的两份权重。
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
exec "${MAIN_CHECKOUT}/.venv/bin/modelscope" download Comfy-Org/SenseNova-U1 \
    checkpoints/sensenova_u1.6_8b_mot_int8_convrot.safetensors \
    loras/sensenova_u1.6_8b_mot_8step_lora_bf16.safetensors \
    --local-dir "${MODELS_ROOT}/SenseNova-U1" "$@"
