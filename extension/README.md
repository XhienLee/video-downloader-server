# Stashd Sender (prototype)

Toolbar popup, right-click menu and badge for your own Stashd server. Manifest V3, Chrome and Firefox 128+.

## Install
- **Chrome / Edge:** `chrome://extensions` → Developer mode → Load unpacked → pick this folder.
- **Firefox:** `about:debugging` → This Firefox → Load Temporary Add-on → pick `manifest.json`.

Then open the extension's settings, enter the server address (e.g. `http://127.0.0.1:8000`) and the password if you set `STASHD_PASSWORD`. The browser asks once to let the extension reach that one address.

## Use
- Click the toolbar button (or Alt+Shift+S), choose type and quality, press Send. The popup shows the live queue.
- Right-click a page or a link → "Send … to Stashd" uses your default type and quality.
- On a channel, profile or playlist page the button becomes "Add channel" and calls `/channels` instead.
- The badge shows how many downloads are in progress; the worker only polls while something is active.

## How it differs from the original sketch (matched to the server code)
| Sketch | This server |
|---|---|
| `POST /api/downloads` | `POST /api/v1/jobs` with `{url, kind, quality}` |
| `Authorization: Bearer <token>` | HTTP Basic: `Authorization: Basic base64(":" + password)` (user name ignored) |
| token in `storage.sync` | password in `storage.local`, so it is not uploaded to your browser account |
| CORS | The server sends no CORS headers; the granted host permission is what makes calls work |

## Design notes
- The page you're on is a **ticket**; its stub is the verdict (site name, "Channel" or "Not supported"). Sending dips the ticket and drops the new row into the queue.
- Queue rows are flat with hairlines, not cards. The five-segment rail matches the web UI.
- Progress uses `transform`, not width. Reduced-motion is respected, targets grow to 44px on touch, every icon-only button has a label, and errors appear next to the field that caused them.
- Font: Schibsted Grotesk (variable, SIL OFL 1.1), bundled as `font.woff2` so nothing loads from the network.
