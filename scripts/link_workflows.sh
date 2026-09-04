#!/usr/bin/env bash
# 把一棵树的 configs/workflows/ 接进 ComfyUI 的用户工作流目录，让仓库里的工作流
# 出现在界面侧栏。
#
#   用法: link_workflows.sh <源目录> <链接路径>
#
# 为什么需要这一层：ComfyUI 的工作流侧栏只列它自己的 user 目录，路径永远从
# folder_paths.get_user_directory() 起算，还带 commonpath 逃逸检查
#（third_party/ComfyUI/app/user_manager.py 的 get_request_user_filepath()），
# 仓库路径进不来。软链是唯一不改上游代码的接法，实测两条列目录 API 都能穿透它。
#
# 为什么不直接 `ln -sfn` 了事：目标已是一个真实目录时，ln 不报错，而是静默地在
# 那个目录内部建链接并返回 0 —— 用户目录里本来就可能有同名目录，靠退出码判断
# 成功等于裸奔。故下面显式分三种情形处理，别简化回一行 ln。

set -euo pipefail

SRC="${1:?用法: link_workflows.sh <源目录> <链接路径>}"
LINK="${2:?用法: link_workflows.sh <源目录> <链接路径>}"

if [ ! -d "${SRC}" ]; then
    echo "错误：源目录不存在（${SRC}）" >&2
    exit 1
fi

# -L 要在 -e 之前判：断链（指向已删除的树）对 -e 为假、对 -L 为真，
# 那种链接该被刷新而不是被当成「不存在」重建。
if [ -L "${LINK}" ]; then
    :
elif [ -e "${LINK}" ]; then
    echo "错误：${LINK} 已存在且不是软链，拒绝覆盖。" >&2
    echo "      它可能是你在界面里存过工作流的真实目录；确认无用后手工删除再重跑。" >&2
    exit 1
fi

mkdir -p "$(dirname "${LINK}")"
ln -sfn "${SRC}" "${LINK}"
