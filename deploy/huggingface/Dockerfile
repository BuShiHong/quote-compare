# Hugging Face Spaces（Docker SDK）用镜像：构建时克隆 GitHub 仓库 main 分支
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8010

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Hugging Face Docker Spaces 以 UID 1000 的非 root 用户运行
RUN useradd -m -u 1000 user

RUN git clone --depth 1 https://github.com/BuShiHong/quote-compare.git /app \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && chown -R user:user /app

USER user
WORKDIR /app

EXPOSE 8010

CMD ["sh", "-c", "python -m uvicorn app:app --host 0.0.0.0 --port ${PORT:-8010}"]
