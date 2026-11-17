#!/usr/bin/env bash
# 原生ModelScope按文件下载和断点续传，完成后按官方HF分片哈希核验。
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
music_dest="${MODELS_ROOT}/ACE-Step-1.5"
"${MAIN_CHECKOUT}/.venv/bin/modelscope" download Comfy-Org/ace_step_1.5_ComfyUI_files \
    split_files/diffusion_models/acestep_v1.5_xl_sft_bf16.safetensors \
    split_files/text_encoders/qwen_0.6b_ace15.safetensors \
    split_files/text_encoders/qwen_4b_ace15.safetensors \
    split_files/vae/ace_1.5_vae.safetensors --local-dir "${music_dest}" "$@"
# Comfy-Org/ACE-Step-1.5 revision 371bb1680f8c88d8c1083f6ffb6330d3d55bff76
cd "${music_dest}"
sha256sum --check <<'CHECKSUMS'
3c05ae268353b3540fb1fd7db4fd77ffbda9802ec641b624e15648e030ecf3ce  split_files/diffusion_models/acestep_v1.5_xl_sft_bf16.safetensors
fd4590c82153b8ddb67e15a2e7aaa8afa8b83a858c8a9b82a4831063156aa7a7  split_files/text_encoders/qwen_0.6b_ace15.safetensors
ffe5ffb855086c2ab55e467e9859fb01894781020a0376484dd19de166b79873  split_files/text_encoders/qwen_4b_ace15.safetensors
6de92e3a862acd287e08b024ac90f0783a8635451b728721a33ff03565bcb2bb  split_files/vae/ace_1.5_vae.safetensors
CHECKSUMS
