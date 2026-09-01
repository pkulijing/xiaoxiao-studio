#!/usr/bin/env bash
# 下载生图链路的权重：文生图 Z-Image-Turbo int8 + 图生图 Qwen-Image-Edit-2511 int8。
#
# 全部走 ModelScope（`.cn` 在 no_proxy 里，国内直连远快于走代理拉 HuggingFace）。
# 本脚本只做 modelscope CLI 不管的那两件编排：仓库到落盘目录的映射、以及把仓内
# `split_files/` 前缀拍平成 ComfyUI 的目录约定。下载本身（并发、断点、校验）原样交给
# modelscope，不重造。
#
# 权重落点由 scripts/_paths.sh 统一解析（主 checkout 的 models/），从主树跑还是从任一
# worktree 跑都落在同一份权重上。需要落到别处时用 MODELS_ROOT 覆盖。

set -euo pipefail

# shellcheck source=scripts/_paths.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"

MODELSCOPE="${MAIN_CHECKOUT}/.venv/bin/modelscope"

if [ ! -x "${MODELSCOPE}" ]; then
    echo "错误：找不到 modelscope（${MODELSCOPE}）" >&2
    echo "请先在主 checkout 跑 uv sync。" >&2
    exit 1
fi

echo ">> 权重根目录 : ${MODELS_ROOT}"
echo ">> modelscope : ${MODELSCOPE}"
echo

# 仓内路径 → 拍平后的落点。Comfy-Org 的仓把权重收在 split_files/ 下，而 ComfyUI 要的是
# <base_path>/<diffusion_models|text_encoders|vae|loras>/，故剥掉这层前缀。
flatten_rel() {
    printf '%s' "${1#split_files/}"
}

# 把 <dest>/split_files/<子目录> 提升为 <dest>/<子目录>。
flatten_split_files() {
    local dest="$1"
    [ -d "${dest}/split_files" ] || return 0
    local sub
    for sub in "${dest}"/split_files/*/; do
        [ -d "${sub}" ] || continue
        mkdir -p "${dest}/$(basename "${sub}")"
        mv "${sub}"* "${dest}/$(basename "${sub}")/"
    done
    rm -rf "${dest}/split_files"
}

fetch() {
    local repo="$1" dest="$2"
    shift 2
    echo ">> ${repo}"
    mkdir -p "${dest}"

    # 拍平之后文件已不在仓内路径上，modelscope 会判定它不存在并整份重下（几十 GB）。
    # 所以先按拍平后的落点自己过滤一遍，只把真正缺的交给它。判据用最终文件名，
    # 与 modelscope 的 .incomplete 中间态不会混淆，断点续传照常。
    local missing=() f rel
    for f in "$@"; do
        rel="$(flatten_rel "${f}")"
        if [ -f "${dest}/${rel}" ]; then
            echo "   已就位，跳过：${rel}"
        else
            missing+=("${f}")
        fi
    done

    if [ ${#missing[@]} -eq 0 ]; then
        echo "   该仓无需下载"
        return 0
    fi

    "${MODELSCOPE}" download "${repo}" "${missing[@]}" --local-dir "${dest}"
    flatten_split_files "${dest}"
}

Z_IMAGE="${MODELS_ROOT}/Z-Image"
QWEN_EDIT="${MODELS_ROOT}/Qwen-Image-Edit"

# 文生图：阿里通义 Z-Image-Turbo，6B S3-DiT 蒸馏版，8 NFE。
fetch Comfy-Org/z_image_turbo "${Z_IMAGE}" \
    split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors \
    split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors \
    split_files/vae/ae.safetensors

# 图生图：Qwen-Image-Edit-2511 主干。
fetch Comfy-Org/Qwen-Image-Edit_ComfyUI "${QWEN_EDIT}" \
    split_files/diffusion_models/qwen_image_edit_2511_int8_convrot.safetensors

# 图生图的文本编码器与 VAE 不在上面那个仓，在 Qwen-Image 的规范仓里。
fetch Comfy-Org/Qwen-Image_ComfyUI "${QWEN_EDIT}" \
    split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors \
    split_files/vae/qwen_image_vae.safetensors

# Lightning 4 步 LoRA，把 Qwen-Image-Edit 的采样步数从 40 压到 4。该仓文件在根目录，无需拍平。
fetch lightx2v/Qwen-Image-Edit-2511-Lightning "${QWEN_EDIT}/loras" \
    Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors

echo
echo ">> 完成，落盘清单："
find "${Z_IMAGE}" "${QWEN_EDIT}" -name '*.safetensors' -printf '%10s  %p\n' | sort -k2
