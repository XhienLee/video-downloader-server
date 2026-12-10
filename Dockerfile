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
# Nothing in this image runs as root: not the app, not the health check, not `docker exec`.
# /data is made here and owned by the service user, then declared a volume (a named volume inherits this owner).
RUN useradd --uid 10001 --create-home --home-dir /home/stashd --shell /usr/sbin/nologin stashd \
    && chmod +x docker-entrypoint.sh \
    && mkdir -p /data && chown stashd:stashd /data
ENV STASHD_DATA=/data PYTHONUNBUFFERED=1 HOME=/home/stashd
VOLUME /data
USER stashd
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -I -c "import urllib.request as u;u.urlopen('http://localhost:8000/healthz')"
ENTRYPOINT ["./docker-entrypoint.sh"]
# One process on purpose: the queue, workers and rate limiter live in memory. Do not add --workers.
CMD ["python", "app.py", "--host", "0.0.0.0"]
