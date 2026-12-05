#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -x "${ROOT}/.venv/bin/python" ]]; then
  PYTHON_BIN="${ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
else
  echo "未找到 python3，请先安装 Python 3.12+。" >&2
  exit 1
fi

exec "${PYTHON_BIN}" "${ROOT}/app/chat_web.py" --no-open "$@"
