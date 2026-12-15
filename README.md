<p align="center"><img src="server/docs/logo.svg" alt="Stashd" width="360"></p>

# Stashd

[![server tests](https://github.com/XhienLee/stashd/actions/workflows/server-tests.yml/badge.svg)](https://github.com/XhienLee/stashd/actions/workflows/server-tests.yml)
[![telegram tests](https://github.com/XhienLee/stashd/actions/workflows/telegram-tests.yml/badge.svg)](https://github.com/XhienLee/stashd/actions/workflows/telegram-tests.yml)

A self-hosted download server for [yt-dlp](https://github.com/yt-dlp/yt-dlp), with two optional remote controls.
Paste a link, pick video or audio, and Stashd queues the download on your own machine.

| Part | What it is | Docs |
|---|---|---|
| [`server/`](server/) | The Stashd web service and JSON API (Python, FastAPI, Docker) | [server/README.md](server/README.md) |
| [`telegram/`](telegram/) | A private Telegram bot: send it a link, get the file | [telegram/README.md](telegram/README.md) |
| [`extension/`](extension/) | Browser extension for Chrome, Edge, Brave and Firefox that sends the page you are on to your server | [extension/README.md](extension/README.md) |

Only the server is required. The bot and the extension are remote controls for it.

## Quick start

```bash
cp server/.env.example server/.env
docker compose up -d --build
```

Open <http://localhost:8000>. To add the Telegram bot, see [telegram/README.md](telegram/README.md) and run
`docker compose --profile telegram up -d --build`.

## Releases

Each part is released on its own tag: `ext-v*` builds and publishes the extension packages. Earlier tags `ext-v0.3.1` and
`ext-v0.3.2` were `v0.3.1` and `v0.3.2` in the old `stashd-extension` repository.

## History

This repository was assembled from three: `video-downloader-server` (now `server/`), `stashd-tg` (now `telegram/`) and
`stashd-extension` (now `extension/`). Their full commit history is kept.

## Licence

[GNU AGPL-3.0](LICENSE), Copyright (c) 2026 XhienLee.
