<p align="center"><img src="docs/logo.svg" alt="Stashd" width="320"></p>

# Stashd Sender

A browser extension that sends the page you're on to **your own [Stashd](https://github.com/XhienLee/video-downloader-server/tree/main/server) server**, lets you pick videos from channel pages, and shows the queue with live progress. Open source, no tracking, no server of its own.

Works in **Chrome, Edge, Brave** (Chromium 116+) and **Firefox** (128+).

## What is Stashd
[Stashd](https://github.com/XhienLee/video-downloader-server/tree/main/server) is a self-hosted download server you run yourself. This extension is only a remote control: it sends a page address to your server and shows what your server reports back. It downloads nothing on its own, and it does not work without a running Stashd server instance.

Use it only for content you own or have permission to save.

## Features
- **One-click send** for the current page, with type (video or audio), quality, and extras (subtitles, thumbnail, description, info).
- **Live queue** with five-stage progress, over the server's event stream, with automatic reconnect.
- **Channel pages:** add the channel, then tick the videos you want, with thumbnails and "Load older videos".
- **Send all tabs:** queue every supported video tab in the window.
- **Right-click menu** on pages and links, and the shortcut **Alt+Shift+S**.
- **Toolbar badge** with the number of active downloads, and optional finish notifications.
- **Save file / Save ZIP** to your computer when a job finishes.
- Light and dark mode, with two designs (see [Designs](#designs)).

Supported links: YouTube, TikTok, Instagram, Facebook.

## Install
Download the zips from the [latest release](https://github.com/XhienLee/video-downloader-server/releases?q=ext-v), or build them yourself with `python build.py` in this folder (needs only Python 3; see [DEV.md](DEV.md)). Built zips are written to `dist/`. The extension is not on the Chrome Web Store or Firefox Add-ons.

### Chrome / Edge / Brave
1. Unzip `dist/stashd-sender-chrome-<version>.zip` into a folder you will keep.
2. Open `chrome://extensions` (Edge: `edge://extensions`) and switch on **Developer mode**.
3. Click **Load unpacked** and choose the folder.

### Firefox
Release Firefox only keeps **signed** add-ons, so there are two routes:
- **Try it (temporary):** open `about:debugging`, choose **This Firefox**, then **Load Temporary Add-on**, and pick `manifest.json` from the unzipped folder. It is removed when Firefox closes.
- **Keep it:** sign the add-on for your own use (free, unlisted; see [DEV.md](DEV.md#firefox-permanent-install)), or use Firefox Developer Edition, Nightly or ESR, where unsigned add-ons can be allowed.

## First run
1. Click the toolbar icon, then **Open settings**.
2. Enter your [Stashd](https://github.com/XhienLee/video-downloader-server/tree/main/server) server address (for example `http://127.0.0.1:8000`) and password. Leave the password empty if your server has no login. It is the same value as `STASHD_PASSWORD`. The password is forgotten when the browser closes; tick **Remember the password on this device** in the settings to keep it (it is then stored unencrypted in the browser profile).
3. Press **Save and test**, and allow the address when the browser asks. It asks for that one address only.
4. Open a video page and press **Send to Stashd**.

## Designs
- **Classic** (default): soft teal, rounded cards, a perforated ticket for the current page.
- **Consignment**: container blue and safety yellow, square freight-paperwork look.

Pick one when building. See [DEV.md](DEV.md).

## Privacy
No analytics, ads, tracking or crash reports. Page addresses go only to the server you enter. Settings stay on your device and are never synced. Details and the reason for each permission are in [PRIVACY.md](PRIVACY.md).

If your server is not on `localhost` or a trusted network, use HTTPS or a VPN: with plain HTTP your password and links travel unencrypted.

## Build it yourself, contribute
See [DEV.md](DEV.md) for building, tests, and the GitHub Actions check.

## Licence
[GNU AGPL-3.0](LICENSE), Copyright (c) 2026 XhienLee. You may use and modify it, but if you share a modified version, or run one as a network service, you must offer its source under the same license. Bundled fonts (Schibsted Grotesk, and Anton in the Consignment design) are under the SIL Open Font License 1.1; their licences are in `src/licenses/` and `themes/consignment/licenses/`.
