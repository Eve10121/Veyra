FROM node:22-slim AS controls
WORKDIR /build/tools/ui-components
COPY tools/ui-components/package*.json ./
RUN npm ci --ignore-scripts --no-fund --no-audit
COPY tools/ui-components/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    VEYRA_PORT=8765

WORKDIR /app

# 仅安装精简后的两个运行依赖，保持镜像轻量化
RUN pip install --no-cache-dir "httpx>=0.27" "python-docx>=1.1"

COPY pyproject.toml start.sh ./
COPY app ./app
COPY --from=controls /build/app/web/static/theater/vendor/ ./app/web/static/theater/vendor/
COPY assets ./assets
COPY data/extensions ./defaults/extensions
COPY tools/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod +x /app/start.sh /usr/local/bin/docker-entrypoint.sh \
    && rm -f /app/app/.env

VOLUME ["/app/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; p = os.environ.get('VEYRA_PORT', '8765'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health', timeout=3)" || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
