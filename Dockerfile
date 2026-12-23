# 免费 AI 额度巡检台 · NAS 常开版
# 零依赖标准库；镜像只放运行必需文件，非 root 用户运行。
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    QUOTA_WATCH_NAS=1 \
    QUOTA_WATCH_DATA_DIR=/data

WORKDIR /app

# 只拷贝运行必需文件；内部简报、本地配置、报告等由 .dockerignore 排除
# --chmod=644：源文件权限再严（600 等），非 root 用户也读得到（NAS 部署实测踩坑）
COPY --chmod=644 quota_watch.py config.example.json ./

# 非 root 用户 + 可写数据卷（配置 / 状态 / 管理员口令哈希都存这里）
RUN groupadd --gid 10001 qwatch \
    && useradd --uid 10001 --gid qwatch --no-create-home --shell /usr/sbin/nologin qwatch \
    && mkdir -p /data && chown -R qwatch:qwatch /data

USER 10001:10001

EXPOSE 8766

# 只探端口是否可连，不访问任何页面，避免绕过管理员登录
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import socket; s=socket.create_connection(('127.0.0.1',8766),2); s.close()" || exit 1

CMD ["python", "quota_watch.py", "serve", "--nas", "--data-dir", "/data"]
