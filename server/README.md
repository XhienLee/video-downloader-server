<p align="center"><img src="docs/logo.svg" alt="Stashd" width="360"></p>

# Stashd server

[![tests](https://github.com/XhienLee/video-downloader-server/actions/workflows/server-tests.yml/badge.svg)](https://github.com/XhienLee/video-downloader-server/actions/workflows/server-tests.yml)

**Stashd** is a self-hosted web service and API for [yt-dlp](https://github.com/yt-dlp/yt-dlp). Paste a link from YouTube, TikTok, Instagram or Facebook, pick video or audio, and it queues the download, shows live progress, and keeps the file for a few days.

Use it only for content you own or have permission to save. Downloading from these platforms can break their terms and copyright law.

## Features

- Works with YouTube, TikTok, Instagram and Facebook links. An allowlist rejects everything else, unless you turn on `STASHD_ALLOW_ANY_SITE` (see **Other sites** below).
- **Check link** first: shows title, uploader, length and estimated size for each quality.
- Video (1080p, 720p, 480p, merged to MP4) or audio (MP3, M4A).
- **Thumbnails** in the preview and the queue. The server saves its own copy, so they keep working after the platform's link expires.
- **Bulk download:** paste several links (one per line, any mix of the four sites), choose one quality, press Add all. Bad links are skipped and left in the box.
- **Channels (albums):** open the **Channels** tab, paste a channel, profile or playlist link and press **Add channel**. Each channel becomes an album card (picture, name, video count). Click it to see every video with its thumbnail, length, date and views, tick the ones you want, then press **Download selected**, **Download all**, **Download and save** or **Remove selected**. Search, sort, **Refresh** (new uploads) and **Load more** (older videos) are on the channel page. Any video you download the normal way is filed under its channel automatically.
- **Follow a channel:** on a channel page, tick **Follow this channel** and Stashd checks it for new videos on a schedule (`STASHD_AUTO_REFRESH_MINUTES`, default every 3 hours; 0 turns it off). Tick **Download new videos automatically** to queue them too, using the Type, Quality and Extras you had selected when you ticked it (press **Use the options below** to change them later). Only videos that appear after you turn it on are downloaded, at most `STASHD_AUTO_DOWNLOAD_MAX` (default 10) per check. A failed check is shown on the panel as a short note.
- **ZIP:** **ZIP of all downloaded** (or **ZIP of N selected**) on a channel page streams one ZIP of the downloaded videos and their extras. A job that has extras also gets **Save all (ZIP)** in the queue.
- **Extras:** the **Extras** menu next to Type and Quality adds **Subtitles**, **Description**, **Thumbnail** and **Info file (JSON)** to a download. They are saved next to the video: in the ZIP, and in `STASHD_EXPORT_DIR` or `data/saved/` beside the video file, named like it (`Title.en.srt`, `Title.description`, `Title.jpg`, `Title.info.json`). Subtitles use the languages in `STASHD_SUB_LANGS` (default `en`; automatic captions are used when there are no uploaded ones). Needs ffmpeg for the subtitle and thumbnail conversion. Your choice is remembered in the browser.
- **Download and save:** also keeps a permanent copy in `STASHD_EXPORT_DIR`, or in `data/saved/<Site>/<channel>/` if no export folder is set. Plain downloads still expire after the retention period.
- **Saved statistics:** per platform and overall: downloads, failures, total size and peak download speed. They are stored in the database and survive restarts; removing a job or an expired file never lowers them. The platform health history and a paused platform also survive restarts. "Reset statistics" clears the counters.
- **Export folder:** set `STASHD_EXPORT_DIR` and every finished file is also copied to `<folder>\<Site>\<uploader>\`. Those copies are never auto-deleted.
- Queue with live progress (queued, extracting, downloading, processing, done), retry, cancel and remove.
- Automatic retries with backoff for temporary errors such as rate limits and network drops.
- Same link and options twice returns the existing job instead of downloading again.
- Platform health panel with a circuit breaker: if a site keeps failing, new jobs pause for a few minutes.
- Per-site cookie files for logins, with expiry warnings in the health panel.
- Files are deleted automatically after `STASHD_RETENTION_DAYS` (default 7).
- Limits on duration, file size, free disk, queue length and requests per minute.
- Light and dark themes: sun, monitor and moon icons in the header. The default is **System**, which follows your device and changes with it; the sun and moon icons override it.
- A JSON API and server-sent events for your own tools.

## Companion projects

Both talk to Stashd's JSON API, so they need a running Stashd and work the same with or without a password.

- **[extension](../extension)** is a browser extension (Chrome, Edge, Brave, Firefox; Manifest V3). It sends the page you are on, or a channel's videos, to your Stashd server and shows a live download queue.
- **[telegram bot](../telegram)** is a private Telegram bot. Send it a link, pick a format, and it queues the job in Stashd, shows progress in one message, then sends the file (up to Telegram's 50 MB bot limit) or a link. It uses long polling, so it needs no public URL or open port, and it only answers the Telegram IDs you list in `ALLOWED_USERS`. Set `STASHD_PASSWORD` before using it. If the bot runs in the same Docker network, add its Stashd host name (for example `stashd`) to `STASHD_ALLOWED_HOSTS`, or the host check below returns `403`.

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
(there is no login unless you set `STASHD_PASSWORD`, so only do this on a network you trust). Stop with Ctrl+C.

Want to look around without downloading anything? Run `STASHD_ENGINE=demo python app.py`.
On Windows PowerShell: `$env:STASHD_ENGINE="demo"; python app.py`.

## Quick start (Docker)

```bash
cp .env.example .env
docker compose up -d --build
```

(Run this inside `server/`. To run the server and the Telegram bot together, use the compose file in the repository root.)

Open http://localhost:8000. Your data lives in `./data` (database, files, cookies).

The container never runs as root: the app, the health check and `docker exec` all use user `10001`. On Windows and Mac (Docker Desktop) nothing more is needed. On Linux, make the data folder yours to give once before the first start: `mkdir -p data && sudo chown -R 10001:10001 data`. If you forget, the container stops with that exact command in its log.
Logs: `docker compose logs -f`. Update: `docker compose restart` (it updates yt-dlp on start) or rebuild.

## Setup

1. **Login is off by default.** Stashd listens on `127.0.0.1` (this computer only) by default, and the Docker setup is also local-only. Before you let anyone else reach it, set `STASHD_PASSWORD` (see **Password** below) or put it behind a VPN, Tailscale, or a reverse proxy with authentication.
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
| `STASHD_MAX_EXPAND` | 50 | Videos listed at a time from one channel or playlist (also the "Load more" step) |
| `STASHD_MAX_CHANNEL_VIDEOS` | 500 | Most videos kept on one channel page |
| `STASHD_MIN_INTERVAL` | 1.5 | Seconds between requests to the same site |
| `STASHD_PROBE_TTL` | 300 | Seconds a link check is cached |
| `STASHD_MAX_ATTEMPTS` | 3 | Tries per job before it fails for good |
| `STASHD_BACKOFF` | 30,120,600 | Seconds to wait before each retry |
| `STASHD_PASSWORD` | (empty) | Asks for this password on every page and call. Empty means no login (see **Password**) |
| `STASHD_ALLOW_ANY_SITE` | 0 | `1` accepts links from any public site yt-dlp supports (see **Other sites**) |
| `STASHD_AUTO_REFRESH_MINUTES` | 180 | How often followed channels are checked. 0 turns automatic checking off |
| `STASHD_AUTO_DOWNLOAD_MAX` | 10 | Most new videos queued per check of one channel |
| `STASHD_CONVERT_H264` | 1 | Re-encode videos that arrive as AV1 or VP9 (common on Facebook) to H.264, so Windows' player, older phones, TVs and Telegram can play them. Costs a few seconds of CPU per short video; `0` keeps the original file |
| `STASHD_SUB_LANGS` | en | Languages for the Subtitles extra, comma separated (e.g. `en,es`; `en.*` for every English variant) |
| `STASHD_AUTO_UPDATE` | 1 | Docker only: update yt-dlp on every container start |
| `STASHD_ALLOWED_HOSTS` | (empty) | Extra host names Stashd answers to, comma separated (e.g. `nas,stashd.lan`). `localhost` and IP addresses always work. See **Host and cross-site protection** |
| `STASHD_TRUST_PROXY` | 0 | Behind a reverse proxy: count rate limits and wrong-password lockouts against the client in `X-Forwarded-For`, and skip the host-name check (the proxy decides the public name). Cross-site POSTs are still refused |
| `STASHD_PROXY_HOPS` | 1 | Reverse proxies in a row in front of Stashd (for example Cloudflare, then nginx = 2) |
| `STASHD_TRUSTED_PROXIES` | loopback and private ranges | `X-Forwarded-For` is only believed when the connection comes from one of these addresses or networks, comma separated |

## Project layout

```
app.py            start here
stashd/           main.py (API), jobs.py (queue and workers), channels.py (channel albums), engine.py (yt-dlp),
                  db.py, infra.py, security.py, errors.py, config.py, static/index.html (UI)
tests/            pytest
```

## Host and cross-site protection

Even with no password, Stashd refuses two things a web page you visit could try against a server on your own machine:

- **Unknown host names** (DNS rebinding). Open it as `http://localhost:8000`, by IP address, or add your own name to `STASHD_ALLOWED_HOSTS`. A request for any other name gets `403`.
- **Cross-site changes.** A POST, PUT or DELETE whose `Origin` is another website gets `403`. The Stashd page itself, the [browser extension](../extension), the [Telegram bot](../telegram), `curl` and other scripts (no `Origin`) are unaffected.

Behind a reverse proxy (`STASHD_TRUST_PROXY=1`) the host-name check is off, because the proxy decides the public name, but cross-site changes are still refused. The page's `Origin` must match the `Host` the proxy passes on, its `X-Forwarded-Host`, or a name in `STASHD_ALLOWED_HOSTS`. Caddy keeps `Host` by default; for nginx add `proxy_set_header Host $host;` (or list your domain in `STASHD_ALLOWED_HOSTS`). Keep the password or the proxy's own authentication on. `/healthz` and `/readyz` are never checked.

## Password

Set `STASHD_PASSWORD` in `.env` and restart. Every page, API call, file download and ZIP then needs it; only `/healthz` and `/readyz` (the Docker health check) stay open. Leave it empty to run with no login, which is the default and fine while Stashd only listens on this computer.

- The browser shows its own sign-in box. Type anything as the user name and the password in the second field. The browser remembers it until you close it.
- Scripts: `curl -u me:YOUR_PASSWORD http://localhost:8000/api/v1/jobs`.
- More than 10 wrong passwords a minute from one address are refused for a minute, so the password can't be guessed by trying many.
- This is HTTP Basic, which sends the password with every request without encrypting it. On `localhost` that is fine. Over a network or the internet, put Stashd behind HTTPS (Caddy or nginx, see Setup) or a VPN.
- It is one shared password, not accounts. Pick a long one.

## Other sites

yt-dlp supports well over a thousand sites. By default Stashd accepts only the four named ones. With `STASHD_ALLOW_ANY_SITE=1` it also accepts any other site, which is shown as **Other sites** (queue, statistics, export folder `Other sites/<uploader>`). Cookies for all of them go in one file, `data/cookies/other.txt`; cookies only apply to the domains written in the file.

Before a link is accepted the address must be a normal public website name (not an IP address, a single-word name or a `.local`, `.internal` or `.lan` name) and every address it resolves to must be public, so the server can't be pointed at your router, your PC or a cloud metadata address. This is a best-effort check. A site that redirects to a private address after the check is not caught. Unless you set `STASHD_PASSWORD`, there is no login, so anyone who can open this page could make the server fetch from any public site, and some sites need an extractor update or cookies to work. Turn this on only when the server is yours alone, or behind your own access control.

### Hardening Other sites

The built-in check cannot control where yt-dlp connects after it accepts a link, so a site that redirects to a private address, or a DNS answer that changes, can get through. Close that gap outside the app by stopping the downloader from reaching your own network. These are examples; test them on your system.

- **Windows, running `python app.py`:** block the Python that runs Stashd from reaching private ranges. In an administrator Command Prompt (use the real path of the `python.exe` that Task Manager shows for Stashd, under Details, Open file location):
  `netsh advfirewall firewall add rule name="Stashd no LAN" dir=out action=block program="C:\path\to\python.exe" remoteip=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16,100.64.0.0/10,fc00::/7,fe80::/10`
  Do not block `127.0.0.0/8`: Python on Windows uses it internally. If you also serve Stashd to your phone and it stops answering, turn the rule off in Windows Defender Firewall to check. Remove it with `netsh advfirewall firewall delete rule name="Stashd no LAN"`.
- **Linux with Docker:** drop traffic from the container network to private ranges before it leaves the host. Find the subnet with `docker network inspect stashd_default`, then for each range run `sudo iptables -I DOCKER-USER -s SUBNET -d 192.168.0.0/16 -j DROP` (repeat for `10.0.0.0/8`, `172.16.0.0/12`, `169.254.0.0/16`). Run this last, so it sits above the drops and replies to connections that came in still get through: `sudo iptables -I DOCKER-USER -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT`. These rules are lost on reboot unless you save them (for example with `iptables-persistent`).
- **Anywhere:** send outgoing traffic through a filtering proxy that refuses private destinations and does its own DNS, then set `HTTPS_PROXY` and `HTTP_PROXY` for Stashd. yt-dlp honours them. This also closes the rebinding gap, because the proxy resolves and connects in one step.
- Keep `STASHD_ALLOW_ANY_SITE` off unless you need it.

## Bulk downloads: be gentle

Downloading many videos quickly is what gets an IP blocked or an account flagged. Stashd paces requests per site (`STASHD_PER_SITE`, `STASHD_MIN_INTERVAL`) and stops sending jobs to a platform that keeps failing, but a large batch of Instagram or TikTok links can still trigger blocks. Start small, use a throwaway account for cookies, and prefer YouTube playlists, which are the most tolerant. Listing an Instagram or TikTok profile usually needs a cookie file.

## Things to know

- **Where files go.** Everything lives in `data/files` and is deleted after the retention period. For permanent copies use `STASHD_EXPORT_DIR`, press **Download and save** on a channel page, or press Save file in the browser.
- **Channel pages list, they don't probe.** Listing a channel is one request, so sizes are shown only after a video is downloaded. Instagram and TikTok often give fewer details (no views, no picture) and usually need a cookie file.
- **Following only reads the first page.** A check lists the newest `STASHD_MAX_EXPAND` videos. If a channel posts more than that between two checks, the older ones are not seen; shorten `STASHD_AUTO_REFRESH_MINUTES` or raise `STASHD_MAX_EXPAND`. Following needs the channel link, so a channel that only exists because you downloaded one of its videos must be added with **Add channel** first.
- **Extras are a different request.** Asking for subtitles on a video you already downloaded without them downloads it again, as a second job. Sidecar files count toward the storage shown in the panel but not toward the download totals.
- **Statistics start fresh** after updating to this version: older downloads did not record their speed, so only new downloads are counted.
- **Single process.** The queue, workers and rate limiter are in memory and the database is local SQLite. Do not run multiple uvicorn workers or replicas.
- **Keep yt-dlp current.** Platforms change often. The container updates yt-dlp on start; restart it (e.g. a weekly cron) to stay current. "Extractor needs an update" errors mean it is time.
- **YouTube** may need cookies, and a JS runtime (Deno is bundled in the image). From datacenter IPs it often shows a bot check.
- **Instagram and private Facebook** posts need a login. Export cookies in Netscape format to `data/cookies/<site>.txt` (`youtube.txt`, `instagram.txt`, `tiktok.txt`, `facebook.txt`). Treat these files as passwords.
- **Behind a reverse proxy**, set `STASHD_TRUST_PROXY=1`, make sure the proxy sets `X-Forwarded-For` and passes the original `Host`, and let only the proxy reach Stashd's port (keep `127.0.0.1:8000:8000` in `docker-compose.yml`, or a private Docker network). Stashd only believes `X-Forwarded-For` from `STASHD_TRUSTED_PROXIES`, so a client that reaches the port directly cannot fake its address, but a proxy that is not on that list is ignored. With two proxies in a row set `STASHD_PROXY_HOPS=2`. Turn off response buffering for `/api/v1/events`.
- **Watermarks:** yt-dlp normally returns TikTok's clean file, but extractors vary. Try several real links.

## API (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/probe` | `{url}` → title, qualities, size estimates |
| POST | `/expand` | `{url}` → plain list of video links behind a channel (kept for scripts; the UI uses `/channels`) |
| POST | `/jobs` | `{url, kind: video\|audio, quality, extras}` → job (201 new, 200 existing). `extras` is any of `subs`, `description`, `thumb`, `meta` |
| POST | `/jobs/bulk` | `{urls, kind, quality, extras}` → one result per link |
| GET | `/jobs`, `/jobs/{id}` | list / fetch |
| POST | `/jobs/{id}/retry`, `/cancel` | |
| DELETE | `/jobs/{id}` | remove job and file |
| GET | `/jobs/{id}/file` | download (Range supported) |
| GET | `/jobs/{id}/zip` | the file and its extras as one ZIP |
| GET | `/events`, `/jobs/{id}/events` | server-sent events |
| GET | `/platforms/health`, `/system` | status panels. `/platforms/health` gives each platform a `stats` object and `/system` gives a `totals` object, plus `allow_any_site` and `auto_refresh_min` (see below) |
| POST | `/stats/reset` | clear the download totals and peak speed |
| GET | `/channels`, `/channels/{id}` | list albums / one channel with its videos and their download status |
| POST | `/channels` | `{url}` → add or update a channel from its link |
| POST | `/channels/{id}/refresh` | `{more: bool}` → check for new uploads, or list older ones |
| POST | `/channels/{id}/download` | `{video_ids \| null, kind, quality, save, extras}` → queue the picked videos (null = all) |
| POST | `/channels/{id}/follow` | `{follow, auto_download, kind, quality, save, extras}` → turn following and automatic downloads on or off. The channel's `follow` object shows the state and the last check |
| POST | `/channels/{id}/zip` | `{video_ids \| null}` → `{url, videos, files}`; open `url` (valid for 10 minutes) to download the ZIP. 409 `nothing_to_zip` if none of them is downloaded |
| GET | `/zips/{token}` | the ZIP made by the call above, streamed |
| POST | `/channels/{id}/remove` | `{video_ids}` → delete those downloads (videos stay listed) |
| DELETE | `/channels/{id}` | remove the album (downloads are kept) |
| GET | `/channels/{id}/avatar`, `/channel-videos/{id}/thumb` | saved pictures |

 Errors look like `{"error": {"code", "title", "message", "retryable"}}`.

### Statistics fields

`stats` (per platform) and `totals` (all platforms) have the same shape:

| Field | Meaning |
|---|---|
| `done` | downloads completed |
| `failed` | downloads that failed for good |
| `bytes` | total size downloaded |
| `peak_bps` | highest speed of any single download, in bytes per second (sampled about twice a second) |
| `peak_at` | when that peak was seen (Unix time) |

The counters only go up. Removing a job, an expired file or the retention cleanup never lowers them; only `POST /stats/reset` does.

## Tests

They run on the built-in demo engine (no network, no yt-dlp). `tests/test_extras.py` covers extras, ZIP, following and automatic downloads, other-site checks and the saved-copy race; `tests/test_channels.py` covers channels, statistics and migrations; `tests/test_gate.py` covers the password; `tests/test_api.py` covers the HTTP layer.

```bash
pip install -r requirements-dev.txt && pytest -q
```

## License

[GNU AGPL-3.0](LICENSE), Copyright (c) 2026 XhienLee. You may use and modify it, but if you share a modified version, or run one as a network service for other people, you must offer its source under the same license. Third-party components (yt-dlp, FastAPI, python-telegram-bot and others) keep their own licenses. The bundled Schibsted Grotesk font (`stashd/static/fonts/`) is under the SIL Open Font License 1.1, in `stashd/static/fonts/OFL.txt`.
