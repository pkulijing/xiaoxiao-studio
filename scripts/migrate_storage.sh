#!/usr/bin/env bash
# 使用系统 Python，迁移虚拟环境时自身不依赖被迁移的环境。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec /usr/bin/python3 "${SCRIPT_DIR}/migrate_storage.py" "$@"
