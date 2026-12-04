# video-downloader-server

**Stashd** is a self-hosted web service and API for [yt-dlp](https://github.com/yt-dlp/yt-dlp). Paste a link from YouTube, TikTok, Instagram or Facebook, pick video or audio, and it queues the download, shows live progress, and keeps the file for a few days.

Use it only for content you own or have permission to save. Downloading from these platforms can break their terms and copyright law.

## Features

- Works with YouTube, TikTok, Instagram and Facebook links (an allowlist rejects everything else).
- **Check link** first: shows title, uploader, length and estimated size for each quality.
- Video (1080p, 720p, 480p, merged to MP4) or audio (MP3, M4A).
- **Thumbnails** in the preview and the queue. The server saves its own copy, so they keep working after the platform's link expires.
- **Bulk download:** paste several links (one per line, any mix of the four sites), choose one quality, press Add all. Bad links are skipped and left in the box.
- **Channel, profile or playlist:** paste its link and press "List a channel or playlist". It fills the box with up to 50 videos. Delete lines you don't want, then add them all.
- **Export folder:** set `STASHD_EXPORT_DIR` and every finished file is also copied to `<folder>\<Site>\<uploader>\`. Those copies are never auto-deleted.
- Queue with live progress (queued, extracting, downloading, processing, done), retry, cancel and remove.
- Automatic retries with backoff for temporary errors such as rate limits and network drops.
- Same link and options twice returns the existing job instead of downloading again.
- Platform health panel with a circuit breaker: if a site keeps failing, new jobs pause for a few minutes.
- Per-site cookie files for logins, with expiry warnings in the health panel.
- Files are deleted automatically after `STASHD_RETENTION_DAYS` (default 7).
- Limits on duration, file size, free disk, queue length and requests per minute.
- Light and dark themes: follows your system by default, with a switch in the header.
- A JSON API and server-sent events for your own tools.

## Quick start (no Docker)

You need Python 3.10+ and [ffmpeg](https://ffmpeg.org/download.html) on your PATH.
For YouTube, [Deno](https://deno.com) is also recommended.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
python app.py
```

Open http://127.0.0.1:8000. To reach it from other devices: `python app.py --host 0.0.0.0 --port 8000`
(there is no login, so only do this on a network you trust). Stop with Ctrl+C.

Want to look around without downloading anything? Run `STASHD_ENGINE=demo python app.py`.
On Windows PowerShell: `$env:STASHD_ENGINE="demo"; python app.py`.

## Quick start (Docker)

```bash
cp .env.example .env
docker compose up -d --build
```

Open http://localhost:8000. Your data lives in `./data` (database, files, cookies).
Logs: `docker compose logs -f`. Update: `docker compose restart` (it updates yt-dlp on start) or rebuild.

## Setup

1. **No login.** Stashd has no accounts or passwords. It listens on `127.0.0.1` (this computer only) by default, and the Docker setup is also local-only. If you expose it to other people, put it behind something that does access control, such as a VPN, Tailscale, or a reverse proxy with authentication.
2. **Optional: add cookies** for logins. Use a browser extension that exports "cookies.txt" (Netscape format) while signed in,
   and save it as `data/cookies/instagram.txt` (or `youtube.txt`, `tiktok.txt`, `facebook.txt`). Use a throwaway account,
   since platforms can flag accounts used this way. Restart is not needed; the file is read on each job.
3. **Optional: reverse proxy** (Caddy, nginx) for HTTPS. Set `STASHD_TRUST_PROXY=1`, make sure the proxy sets
   `X-Forwarded-For`, and disable response buffering for `/api/v1/events`.
4. **Use it:** paste a link, press Check link, choose type and quality, press Download, then Save file when it is done.

## Settings

All settings are environment variables or lines in `.env`. See `.env.example` for the common ones.

| Variable | Default | Meaning |
|---|---|---|
| `STASHD_HOST`, `STASHD_PORT` | 127.0.0.1, 8000 | Where `app.py` listens |
| `STASHD_DATA` | `./data` | Database, files, cookies |
| `STASHD_ENGINE` | auto | `auto`, `yt-dlp` or `demo` |
| `STASHD_WORKERS` / `STASHD_PER_SITE` | 3 / 2 | Total and per-site parallel downloads |
| `STASHD_RETENTION_DAYS` | 7 | Days before files are deleted |
| `STASHD_MAX_DURATION` / `STASHD_MAX_FILESIZE_MB` | 7200 / 4096 | Per-video limits |
| `STASHD_MIN_FREE_MB` / `STASHD_MAX_ACTIVE_JOBS` | 1024 / 100 | Refuse new jobs beyond these |
| `STASHD_RATE_PER_MIN` | 30 | Requests per minute per client |
| `STASHD_EXPORT_DIR` | empty | Also copy finished files to this folder (e.g. `E:\Videos\Stashd`) |
| `STASHD_MAX_BULK` | 50 | Links accepted in one bulk add |
| `STASHD_MAX_EXPAND` | 50 | Videos listed from one channel or playlist |
| `STASHD_TRUST_PROXY` | 0 | Use the proxy's `X-Forwarded-For` |

## Project layout

```
app.py            start here
stashd/           main.py (API), jobs.py (queue and workers), engine.py (yt-dlp),
                  db.py, infra.py, security.py, errors.py, config.py, static/index.html (UI)
tests/            pytest
```

## Bulk downloads: be gentle

Downloading many videos quickly is what gets an IP blocked or an account flagged. Stashd paces requests per site (`STASHD_PER_SITE`, `STASHD_MIN_INTERVAL`) and stops sending jobs to a platform that keeps failing, but a large batch of Instagram or TikTok links can still trigger blocks. Start small, use a throwaway account for cookies, and prefer YouTube playlists, which are the most tolerant. Listing an Instagram or TikTok profile usually needs a cookie file.

## Things to know

- **Where files go.** Everything lives in `data/files` and is deleted after the retention period. For permanent copies use `STASHD_EXPORT_DIR`, or press Save file in the browser.
- **Single process.** The queue, workers and rate limiter are in memory and the database is local SQLite. Do not run multiple uvicorn workers or replicas.
- **Keep yt-dlp current.** Platforms change often. The container updates yt-dlp on start; restart it (e.g. a weekly cron) to stay current. "Extractor needs an update" errors mean it is time.
- **YouTube** may need cookies, and a JS runtime (Deno is bundled in the image). From datacenter IPs it often shows a bot check.
- **Instagram and private Facebook** posts need a login. Export cookies in Netscape format to `data/cookies/<site>.txt` (`youtube.txt`, `instagram.txt`, `tiktok.txt`, `facebook.txt`). Treat these files as passwords.
- **Behind a reverse proxy**, set `STASHD_TRUST_PROXY=1` and make sure the proxy sets `X-Forwarded-For`. Turn off response buffering for `/api/v1/events`.
- **Watermarks:** yt-dlp normally returns TikTok's clean file, but extractors vary. Try several real links.

## API (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/probe` | `{url}` → title, qualities, size estimates |
| POST | `/jobs` | `{url, kind: video\|audio, quality}` → job (201 new, 200 existing) |
| GET | `/jobs`, `/jobs/{id}` | list / fetch |
| POST | `/jobs/{id}/retry`, `/cancel` | |
| DELETE | `/jobs/{id}` | remove job and file |
| GET | `/jobs/{id}/file` | download (Range supported) |
| GET | `/events`, `/jobs/{id}/events` | server-sent events |
| GET | `/platforms/health`, `/system` | status panels |

 Errors look like `{"error": {"code", "title", "message", "retryable"}}`.

## Tests

```bash
pip install -r requirements-dev.txt && pytest -q
```
