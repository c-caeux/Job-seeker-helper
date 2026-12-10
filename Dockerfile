# 精准就业辅助系统 · 生产镜像
# 适配 Zeabur / Render / Koyeb / Fly.io 等任何支持 Dockerfile 的平台
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8686

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY webapp/requirements.txt ./webapp/requirements.txt
RUN pip install --no-cache-dir -r webapp/requirements.txt

COPY webapp/ ./webapp/

# 数据目录：部署时把持久化卷挂到 /data，容器重建后用户数据不丢
RUN mkdir -p /data
ENV DB_MODE=sqlite \
    DB_SQLITE_PATH=/data/career_assistant.db

WORKDIR /app/webapp
EXPOSE 8686

# gunicorn + gthread：SSE 流式输出需要长连接，gthread 比 sync worker 更合适
# --timeout 300：AI 生成可能较慢，避免 worker 被误判为卡死
CMD ["sh", "-c", "gunicorn -w 2 -k gthread --threads 8 --timeout 300 --graceful-timeout 30 -b 0.0.0.0:${PORT:-8686} app:app"]
