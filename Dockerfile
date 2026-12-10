FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# JavaScript runtime yt-dlp uses to solve YouTube challenges
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY stashd ./stashd
COPY docker-entrypoint.sh .
# The service runs as an unprivileged user. The entrypoint starts as root only to fix the owner of /data (a folder
# Docker creates for a bind mount is owned by root), then drops to this user before anything else runs.
RUN useradd --uid 10001 --create-home --home-dir /home/stashd --shell /usr/sbin/nologin stashd && chmod +x docker-entrypoint.sh
ENV STASHD_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u;u.urlopen('http://localhost:8000/healthz')"
ENTRYPOINT ["./docker-entrypoint.sh"]
# One process on purpose: the queue, workers and rate limiter live in memory. Do not add --workers.
CMD ["python", "app.py", "--host", "0.0.0.0"]
