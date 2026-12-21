#!/usr/bin/env bash
# Build and optionally push linux/arm64 NAS web image (e.g. to Aliyun ACR).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE_TAG="${IMAGE_TAG:-}"
PLATFORMS="${PLATFORMS:-linux/arm64}"
PUSH="${PUSH:-0}"

if [ -z "${IMAGE_TAG}" ]; then
    echo "错误：请通过 IMAGE_TAG 指定目标镜像地址，例如：" >&2
    echo "  IMAGE_TAG=registry.cn-hangzhou.aliyuncs.com/<ns>/xiaoxiao-studio:step1 PUSH=1 bash scripts/build_nas_image.sh" >&2
    exit 1
fi

ARGS=(
    docker buildx build
    --platform "${PLATFORMS}"
    -t "${IMAGE_TAG}"
    -f "${REPO_ROOT}/Dockerfile"
)

if [ "${PUSH}" = "1" ]; then
    ARGS+=(--push)
else
    ARGS+=(--load)
fi

ARGS+=("${REPO_ROOT}")
echo ">> 执行: ${ARGS[*]}"
exec "${ARGS[@]}"
