<p align="center"><img src="server/docs/logo.svg" alt="Stashd" width="360"></p>

# Stashd

[![server tests](https://github.com/XhienLee/video-downloader-server/actions/workflows/server-tests.yml/badge.svg)](https://github.com/XhienLee/video-downloader-server/actions/workflows/server-tests.yml)
[![telegram tests](https://github.com/XhienLee/video-downloader-server/actions/workflows/telegram-tests.yml/badge.svg)](https://github.com/XhienLee/video-downloader-server/actions/workflows/telegram-tests.yml)

A self-hosted download server for [yt-dlp](https://github.com/yt-dlp/yt-dlp), with two optional remote controls.
Paste a link from YouTube, TikTok, Instagram or Facebook, pick video or audio, and Stashd downloads it on your own
machine, shows live progress, and keeps the file for a few days.

Use it only for content you own or have permission to save.

| Part | What it is | Needed? |
|---|---|---|
| [`server/`](server/) | The Stashd web page and JSON API (Python, FastAPI, Docker) | **Yes** |
| [`telegram/`](telegram/) | A private Telegram bot: send it a link, get the file back | Optional |
| [`extension/`](extension/) | Chrome, Edge, Brave and Firefox extension that sends the page you are on to your server | Optional |

The bot and the extension are only remote controls. They need a running server.

## How to use it

### 1. Run the server

You need [Docker](https://docs.docker.com/get-docker/) with Compose. Then:

```bash
git clone https://github.com/XhienLee/video-downloader-server.git
cd video-downloader-server
cp server/.env.example server/.env        # Windows: copy server\.env.example server\.env
docker compose up -d --build
```

Open <http://localhost:8000>.

- **Linux only:** before the first start, give the data folder to the container's user, or it stops and prints
  this exact command in its log: `mkdir -p data && sudo chown -R 10001:10001 data`. Windows and Mac need nothing.
- **Your files** are in `./data` (database, downloads, cookies). Back that folder up.
- The server listens on `127.0.0.1` only, so nobody else on your network can reach it until you decide to.

No Docker? See [Run without Docker](#run-without-docker).

### 2. Download something

1. Paste a link and press **Check link**. You see the title, uploader, length and the size of each quality.
2. Choose **Video** (1080p, 720p or 480p, merged to MP4) or **Audio** (MP3 or M4A), then press download.
3. Watch it move through the queue. When it is done, save the file from the page.

Also on the page: **bulk download** (one link per line), **Channels** (add a channel or playlist, tick the videos
you want, or follow it so new videos are queued automatically) and a ZIP of everything downloaded. The full list
is in [server/README.md](server/README.md).

### 3. Set a password (do this before sharing access)

There is no login by default. If anyone other than you can reach the server (another device, a phone, a tunnel),
set one in `server/.env`:

```
STASHD_PASSWORD=pick-something-long
```

then run `docker compose up -d` again. The bot and the extension use the same password.

### 4. Add the browser extension (optional)

1. Download the Chrome or Firefox zip from the [latest release](https://github.com/XhienLee/video-downloader-server/releases?q=ext-v), or build them yourself (needs only Python 3): `cd extension && python build.py` (the zips appear in `extension/dist/`). They are not on any browser store.
2. Chrome, Edge, Brave: unzip the Chrome one, open `chrome://extensions`, turn on **Developer mode**, press **Load unpacked**
   and pick the folder. Firefox: see [extension/README.md](extension/README.md#firefox) for the two options.
3. Click the toolbar icon, then **Open settings**. Enter your server address (`http://localhost:8000`) and the
   password, and press **Save and test**.
4. Open a video page and press **Send to Stashd**, or use the right-click menu or **Alt+Shift+S**.

### 5. Add the Telegram bot (optional)

1. In Telegram, message **@BotFather**, send `/newbot` and copy the token. Message **@userinfobot** to get your
   numeric id.
2. Set a `STASHD_PASSWORD` in `server/.env` (step 3) and add the bot's host name so the server accepts it:
   ```
   STASHD_ALLOWED_HOSTS=stashd
   ```
3. Create the bot's settings:
   ```bash
   cp telegram/.env.example telegram/.env
   ```
   Fill in `BOT_TOKEN`, `ALLOWED_USERS` (your id) and `STASHD_PASSWORD` (the same password). Set
   `STASHD_URL=http://stashd:8000`.
4. Start both:
   ```bash
   docker compose --profile telegram up -d --build
   ```
5. Send your bot a link. It shows the video's info and format buttons, then sends the file. Telegram limits
   uploads to 50 MB, so larger files come back as a link (set `STASHD_PUBLIC_URL`). Commands: see
   [telegram/README.md](telegram/README.md).

## Run without Docker

You need Python 3.10 or newer and [ffmpeg](https://ffmpeg.org/download.html) on your PATH. For YouTube,
[Deno](https://deno.com) is recommended too.

```bash
cd server
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
python app.py
```

Open <http://127.0.0.1:8000>. To try it without downloading anything, run `STASHD_ENGINE=demo python app.py`.
The bot runs the same way: `cd telegram`, `pip install -r requirements.txt`, `python bot.py`.

## Settings you will probably touch

All in `server/.env`. Everything is optional. The full table is in [server/README.md](server/README.md).

| Setting | Default | What it does |
|---|---|---|
| `STASHD_PASSWORD` | none | Ask for this password on every page and call |
| `STASHD_RETENTION_DAYS` | 7 | Delete downloaded files after this many days |
| `STASHD_EXPORT_DIR` | none | Also copy finished files to `<folder>/<Site>/<uploader>/`, never auto-deleted |
| `STASHD_MAX_FILESIZE_MB` | 4096 | Refuse bigger downloads |
| `STASHD_AUTO_REFRESH_MINUTES` | 180 | How often followed channels are checked (0 turns it off) |
| `STASHD_ALLOWED_HOSTS` | none | Extra host names the server answers to (`localhost` and IPs always work) |
| `STASHD_ALLOW_ANY_SITE` | off | Accept links from any public site, not just the four |

## Update

```bash
git pull
docker compose up -d --build
```

The server also updates yt-dlp each time the container starts (`STASHD_AUTO_UPDATE=1`), which is usually what
fixes a site that suddenly stops working: `docker compose restart`.

## Troubleshooting

| What you see | What to do |
|---|---|
| The container stops right away on Linux | Run `mkdir -p data && sudo chown -R 10001:10001 data` |
| `403` when you open it by a name such as `http://nas:8000` | Add the name to `STASHD_ALLOWED_HOSTS` in `server/.env`, or open it by IP address |
| The bot says it cannot reach Stashd, or gets `403` | `STASHD_URL=http://stashd:8000` in `telegram/.env` and `STASHD_ALLOWED_HOSTS=stashd` in `server/.env` |
| The bot refuses to start | `ALLOWED_USERS` is empty. Put your numeric Telegram id in it |
| A site that worked now fails | `docker compose restart` to update yt-dlp |
| "ffmpeg not found" (no Docker) | Install ffmpeg and make sure it is on your PATH |
| Anyone on the network can use it | Set `STASHD_PASSWORD`, and use HTTPS or a VPN if it is not on your own machine |

To see what is happening: `docker compose logs -f`.

## Repository layout

```
server/      the Stashd service      (README, Dockerfile, tests)
telegram/    the Telegram bot        (README, Dockerfile, tests)
extension/   the browser extension   (README, DEV.md, build.py, tests)
docker-compose.yml   the server, plus the bot under --profile telegram
```

## History

The server and bot are run from source or Docker. The extension is built by GitHub Actions: every push runs the
checks and tests (`extension`), and pushing a tag that starts with `ext-v` (for example `ext-v0.3.3`) also builds the
Chrome and Firefox zips and attaches them to a [GitHub Release](https://github.com/XhienLee/video-downloader-server/releases?q=ext-v).
You can still build them yourself with `python build.py`. This repository was assembled from three:
`video-downloader-server` (now `server/`), `stashd-tg` (now `telegram/`) and `stashd-extension` (now `extension/`).
Their full commit history is kept.

## Licence

[MIT](LICENSE), Copyright (c) 2026 XhienLee.
