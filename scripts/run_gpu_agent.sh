#!/usr/bin/env bash
# Start HomePC GPU Agent (always-on compute service for NAS control plane).
set -euo pipefail
export PATH="${HOME}/.local/bin:${PATH}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_paths.sh"
cd "${REPO_ROOT}"
exec uv run python -m minimax.gpu_agent_server "$@"
