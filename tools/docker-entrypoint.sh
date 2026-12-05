#!/usr/bin/env bash
set -euo pipefail

mkdir -p \
  /app/data/config \
  /app/data/logs \
  /app/data/memory/sessions \
  /app/data/memory/archive \
  /app/data/persona \
  /app/data/extensions

# 首次挂载空 data 卷时，补齐内置扩展（绝不覆盖用户已有修改）
if [[ -d /app/defaults/extensions ]]; then
  for ext_dir in /app/defaults/extensions/*; do
    [[ -d "${ext_dir}" ]] || continue
    name="$(basename "${ext_dir}")"
    if [[ ! -e "/app/data/extensions/${name}" ]]; then
      cp -r "${ext_dir}" "/app/data/extensions/${name}"
    fi
  done
fi

PORT="${VEYRA_PORT:-8765}"
exec python /app/app/chat_web.py --host 0.0.0.0 --port "${PORT}" --no-open "$@"
