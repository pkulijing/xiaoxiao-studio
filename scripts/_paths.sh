# 被本目录下的脚本 source，只定义变量、不执行任何主流程。
#
# 解决的问题：本项目按轮次在独立 git worktree 里开发，而 worktree 只 checkout
# tracked 文件——`third_party/ComfyUI`（外部应用，70 GB）与 `models/`（权重，100+ GB）
# 都在 gitignore 里，于是在 worktree 里它们是空目录。脚本若一律按自身位置反推，
# 从 worktree 跑就找不到 ComfyUI。
#
# 分野是有意的，别改成「全都取主 checkout」或「全都取当前树」：
#
#   应用与权重 → 主 checkout   体积巨大且与轮次无关，按 worktree 复制毫无道理
#   配置       → 当前树        在哪棵树上改的配置就得在哪棵树上生效，否则读到主树旧配置
#
# 最后一条踩过：在 worktree 里给 extra_model_paths.yaml 加了新的权重段，ComfyUI 却是
# 从主 checkout 起的、读的是主树那份，表现为「权重明明在磁盘上、下拉框里却没有」，
# 提交时报 value_not_in_list。故本文件把配置钉在调用所在树。

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# git-common-dir 在主树是相对的 `.git`、在 worktree 里是主树 `.git` 的绝对路径，
# 两种形态都取其父目录得到主 checkout。
_GIT_COMMON_DIR="$(cd "${REPO_ROOT}" && git rev-parse --git-common-dir)"
case "${_GIT_COMMON_DIR}" in
    /*) MAIN_CHECKOUT="$(cd "$(dirname "${_GIT_COMMON_DIR}")" && pwd)" ;;
    *)  MAIN_CHECKOUT="$(cd "${REPO_ROOT}/$(dirname "${_GIT_COMMON_DIR}")" && pwd)" ;;
esac
unset _GIT_COMMON_DIR

COMFY_DIR="${MAIN_CHECKOUT}/third_party/ComfyUI"
MODELS_ROOT="${MODELS_ROOT:-${MAIN_CHECKOUT}/models}"
PATHS_CONFIG="${REPO_ROOT}/configs/extra_model_paths.yaml"

# ComfyUI 的工作流侧栏只列它自己的 user 目录（路径从 folder_paths.get_user_directory()
# 起算并带逃逸检查），仓库里的工作流要经一条软链才看得见。源取当前树 —— 与
# PATHS_CONFIG 同一分野：在哪棵树上改的工作流就在哪棵树上生效；链接落在主 checkout
# 的 ComfyUI 里。路径中的 default 是单用户模式的用户名，本机即是。
WORKFLOWS_DIR="${REPO_ROOT}/configs/workflows"
COMFY_USER_WORKFLOWS="${COMFY_DIR}/user/default/workflows/minimax"
