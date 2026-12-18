FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai HOME=/cache
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tzdata libgomp1 libsndfile1 build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-linux.txt .
RUN python -m pip install --no-cache-dir -r requirements-linux.txt
COPY douyin_asr/ douyin_asr/
COPY server.py .
RUN mkdir -p /cache /app/recordings && chown 1000:1000 /cache /app/recordings
USER 1000:1000
ENTRYPOINT ["python", "server.py"]
