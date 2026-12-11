# Developing Stashd Sender

Building, testing and releasing. For what the extension does, see [README.md](README.md).

## Project layout
```
src/                   shared extension code and assets (popup, settings, background, API client, icons, font)
themes/classic/        teal ticket design (default): theme.css, popup.css, options.css
themes/consignment/    freight-paperwork design, with its own font and licence
manifests/             chrome.json and firefox.json, one per browser
build.py               builds dist/chrome, dist/firefox and the two zips
builder.py             local web page that runs build.py for you
test/                  mock Stashd API and a Playwright test
.github/workflows/     build.yml, the automatic build
```
A theme is a folder of files laid over `src/` at build time. Manifests are separate per browser so neither shows warnings about the other's keys.

## Build locally
Needs Python 3.9+ only.

```
python build.py                                  # Chrome + Firefox, classic design -> dist/
python build.py --design consignment
python build.py --target firefox --firefox-id you@example.com --version 0.4.0 --shortcut Alt+Shift+S
python build.py --check                          # validate manifests and referenced files only
```
Output: `dist/chrome/`, `dist/firefox/` (load these unpacked) and `dist/stashd-sender-<browser>-<version>.zip`.

### The builder page
`python builder.py` opens a local page where you tick browsers, pick the design, optionally set version, Firefox ID and shortcut, press Build, and download the zips. It uses only the standard library and listens on `127.0.0.1` only.

## Tests
```
pip install playwright
playwright install chromium
python build.py
python test/test_ext.py        # 32 checks
node test/storage.test.mjs     # where the password is kept (needs no browser)
```
The test runs the real popup, settings and background code in Chromium against a mock of the Stashd API (real HTTP, real event stream, real password check). The browser extension APIs (storage, permissions, notifications, downloads, tabs) are replaced by a stand-in in `test/shim.js`, so permission prompts, OS notifications and real file downloads are **not** covered. Test in a real browser before a release.

## Auto build (GitHub Actions)
`.github/workflows/build.yml` builds and tests on GitHub's servers.

| Trigger | What happens |
|---|---|
| Push to `main` / `master` | validate, build, test, upload the zips as an artifact |
| Pull request | same, so a broken change is caught before merging |
| Push a tag `v*` (for example `v0.4.0`) | same, with the tag as the version, then a **GitHub Release** with both zips |
| **Actions → Build extension → Run workflow** | same, with a choice of design, a version override and a Firefox ID |

Each run: choose options, `build.py --check`, `build.py`, install Playwright and run `test/test_ext.py`, then upload `dist/*.zip` as the artifact **stashd-sender-packages**. A failing test stops the run, and nothing is released.

No secrets are needed. Releases use the `GITHUB_TOKEN` that GitHub provides to every run.

### Get a build
- **Any run:** Actions, pick a run, then **Artifacts** at the bottom. Artifacts expire after GitHub's retention period (90 days by default).
- **Releases:** the Releases page keeps tagged builds permanently.

### Make a release
1. Update `version` in **both** `manifests/chrome.json` and `manifests/firefox.json` (keep them equal) and commit.
2. Tag and push:
   ```
   git tag v0.4.0
   git push origin v0.4.0
   ```
   The workflow builds `0.4.0` (the tag overrides the manifest version), tests it, and publishes a release with generated notes.
3. Edit the release notes on GitHub if you want.

Tags must look like `v1.2.3`. Browsers want a higher version number for every update.

If the release step fails with a permission error, open Settings → Actions → General → Workflow permissions and choose **Read and write permissions**.

### Firefox add-on ID
Set the `id` in `manifests/firefox.json` once (this repository uses `stashd-sender@xhienlee.github.io`) and never change it afterwards, because Firefox uses it to recognise updates and keep settings. Optionally, a repository variable named `FIREFOX_ID` (Settings → Secrets and variables → Actions → Variables) overrides it in CI builds.

### Build more than one design in CI
CI builds the **classic** design. To build both, turn the job into a matrix over `design` (`classic`, `consignment`). `build.py` clears `dist/<browser>` before each build, so give each design its own output folder (`build.build(..., out="dist-consignment")` from Python).

## Firefox permanent install
Release Firefox runs only signed add-ons. For personal or small-group use you do not need the public store:
1. Make an account on addons.mozilla.org and generate API keys (Tools → Manage API Keys).
2. Make sure the Firefox ID in the manifest is real and permanent, then sign the built folder:
   ```
   npx web-ext sign --source-dir dist/firefox --channel unlisted \
     --api-key "$AMO_JWT_ISSUER" --api-secret "$AMO_JWT_SECRET"
   ```
3. You get a signed `.xpi` that anyone can install from a file or link.

You could add this as a workflow job, storing the keys as repository **secrets** `AMO_JWT_ISSUER` and `AMO_JWT_SECRET`, and attaching the `.xpi` to the release. It is not set up by default because it needs your Mozilla account.

## Add or change a design
1. Copy `themes/classic/` to `themes/<name>/`.
2. Edit `theme.css` (colours, fonts, base components), `popup.css` and `options.css`. If the design needs a font, put the file in the theme folder, reference it from `theme.css`, and put its licence in `themes/<name>/licenses/`.
3. Keep the class names and element ids from `src/popup.html` and `src/options.html`, because the scripts rely on them. A design only changes how they look.
4. Add a line to `THEME_INFO` in `build.py` so the builder shows a description.
5. Run `python build.py --design <name>`, then the tests.

See also [PRIVACY.md](PRIVACY.md) for the privacy policy and the reason for each permission.