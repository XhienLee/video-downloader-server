import functools, http.server, json, shutil, sys, tempfile, threading, time
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent)); import mock

ROOT = Path(__file__).resolve().parents[1]
EXT = Path(tempfile.mkdtemp()) / "ext"
shutil.copytree(ROOT / "dist/chrome", EXT)
(EXT / "bg.html").write_text('<script src="api.js"></script><script src="background.js"></script>')
handler = functools.partial(type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None}), directory=str(EXT))
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 8766), handler).serve_forever, daemon=True).start()
SHIM = (Path(__file__).parent / "shim.js").read_text()
OUT = Path(__file__).parent / "shots"; OUT.mkdir(exist_ok=True)
mock.serve(8765); S = mock.S
base = "http://127.0.0.1:8766/"
results = []

def check(name, cond, extra=""):
    results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + (f"   [{extra}]" if extra and not cond else ""))

def wait(fn, t=6):
    end = time.time() + t
    while time.time() < end:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(0.1)
    return False

def stub(url, title, tabs=()):
    return ("window.__tab=%s;window.__tabs=%s;" % (json.dumps({"url": url, "title": title, "favIconUrl": ""}), json.dumps([{"url": u, "title": t} for u, t in tabs])))

with sync_playwright() as p:
    br = p.chromium.launch()
    ctx = br.new_context(viewport={"width": 400, "height": 640})
    ctx.add_init_script(SHIM)
    bg = ctx.new_page(); bg.goto(base + "bg.html")          # the background script, running as a page
    bg.evaluate("chrome.storage.local.set({server:'http://127.0.0.1:8765',password:'pw',notify:true})")
    shim = lambda k: bg.evaluate("(k)=>(JSON.parse(localStorage.getItem('__shim')||'{}')['_'+k])||[]", k)

    def popup(url="https://www.youtube.com/watch?v=abc123", title="A great talk about things", scheme="light", tabs=()):
        pg = ctx.new_page(); pg.emulate_media(color_scheme=scheme)
        pg.add_init_script(stub(url, title, tabs)); pg.goto(base + "popup.html"); return pg
    def shut(pg): pg.goto("about:blank"); pg.close()

    # 1. single send with extras, live progress through the event stream
    pg = popup()
    check("popup connects", wait(lambda: pg.locator("#host").inner_text() == "127.0.0.1:8765"))
    check("four extras chips", pg.locator("#extras button").count() == 4)
    pg.locator("#extras button[data-v=subs]").click()
    check("chip toggles on", pg.locator("#extras button[data-v=subs]").get_attribute("aria-pressed") == "true")
    pg.locator("#go").click()
    check("job row appears", wait(lambda: pg.locator(".job").count() == 1))
    sent = [l for l in S.log if isinstance(l, dict) and l["path"] == "/api/v1/jobs"][-1]["body"]
    check("extras reach the server", sent["extras"] == ["subs"] and sent["kind"] == "video" and sent["quality"] == "1080p", sent)
    jid = next(iter(S.jobs))
    S.set(jid, state="downloading", stage="downloading", percent=42, speed_bps=2e6, eta_s=30)
    check("progress arrives by event stream", wait(lambda: "42" in pg.locator(".pct").inner_text(), 1.5))
    S.set(jid, state="done", stage="done", percent=100, size_bytes=5_000_000)
    check("done with extras offers ZIP", wait(lambda: "Save ZIP" in pg.locator(".acts").inner_text(), 1.5))

    pg.locator(".acts .tonal").click()
    check("ZIP button downloads /zip with the password", wait(lambda: any(d["url"].endswith(f"/jobs/{jid}/zip") and d["headers"][0]["value"].startswith("Basic ") for d in shim("downloads"))))
    pg.screenshot(path=str(OUT / "popup-video-light.png"))
    pg.emulate_media(color_scheme="dark"); pg.screenshot(path=str(OUT / "popup-video-dark.png")); pg.emulate_media(color_scheme="light")
    check("event stream opened", S.log.count("events-open") >= 1)
    shut(pg)

    # 2. finish notification, only while the popup is closed
    time.sleep(0.5)
    bg.evaluate("poll()")
    j = S.new_job("https://www.youtube.com/watch?v=notif1", "video", "720p", [])
    bg.evaluate("poll()"); time.sleep(0.4)
    S.set(j["id"], state="done", stage="done", percent=100, size_bytes=1000)
    bg.evaluate("poll()")
    check("finish notification created", wait(lambda: any(n["id"].startswith("job:" + j["id"]) for n in shim("notifs"))))
    n = [n for n in shim("notifs") if n["id"].startswith("job:" + j["id"])]
    check("notification has Save button", n and n[0]["o"]["buttons"][0]["title"] == "Save file", n)
    pg = popup(); wait(lambda: pg.locator("#host").inner_text()); time.sleep(0.3)
    j2 = S.new_job("https://www.youtube.com/watch?v=quiet1", "video", "720p", [])
    bg.evaluate("poll()"); time.sleep(0.4); S.set(j2["id"], state="done", stage="done", percent=100)
    bg.evaluate("poll()"); time.sleep(0.6)
    check("quiet while popup open", not any(x["id"].startswith("job:" + j2["id"]) for x in shim("notifs")))
    shut(pg)
    # notifications off: nothing fires
    bg.evaluate("chrome.storage.local.set({notify:false})")
    j3 = S.new_job("https://www.youtube.com/watch?v=off1", "video", "720p", [])
    bg.evaluate("poll()"); time.sleep(0.3); S.set(j3["id"], state="done", stage="done", percent=100); bg.evaluate("poll()"); time.sleep(0.5)
    check("no notification when switched off", not any(x["id"].startswith("job:" + j3["id"]) for x in shim("notifs")))
    bg.evaluate("chrome.storage.local.set({notify:true})")

    # 3. send all open tabs
    tabs = [(f"https://www.youtube.com/watch?v=tab{i}", f"Tab video {i}") for i in range(3)] + [("https://www.youtube.com/watch?v=tab0#t=5", "dup"), ("https://www.youtube.com/", "home"), ("https://example.org/x", "other")]
    pg = popup(tabs=tabs); wait(lambda: pg.locator("#host").inner_text()); pg.locator("#tabs-btn").click()
    check("bulk panel counts 3 unique video tabs", wait(lambda: not pg.locator("#bulk").is_hidden() and "Send 3 tabs" in pg.locator("#bk-h").inner_text()), pg.locator("#bk-h").inner_text())
    pg.screenshot(path=str(OUT / "popup-bulk.png"))
    pg.locator("#bk-go").click()
    check("bulk request carries 3 urls", wait(lambda: any(isinstance(l, dict) and l["path"].endswith("/bulk") and len(l["body"]["urls"]) == 3 for l in S.log)))
    check("bulk result shown", wait(lambda: "3 queued" in pg.locator("#msg").inner_text()), pg.locator("#msg").inner_text())
    shut(pg)

    # 4. channel picker
    pg = popup("https://www.youtube.com/@creator", "Creator - YouTube")
    check("channel button label", wait(lambda: "Add channel" in pg.locator("#golbl").inner_text()))
    pg.locator("#go").click()
    check("picker opens with 40 rows", wait(lambda: not pg.locator("#picker").is_hidden() and pg.locator(".pk-row").count() == 40), str(pg.locator(".pk-row").count()))
    check("downloaded and queued rows are disabled", pg.locator(".pk-row.off").count() == 2)
    check("download disabled with none picked", pg.locator("#go").is_disabled())

    pg.locator("#pk-new").click()
    check("All new picks the 38 shown", "Download 38 selected" in pg.locator("#golbl").inner_text(), pg.locator("#golbl").inner_text())
    pg.locator("#pk-none").click()
    pg.locator(".pk-row input").nth(3).check(); pg.locator(".pk-row input").nth(4).check()
    check("two selected", "Download 2 selected" in pg.locator("#golbl").inner_text())
    check("thumbnails lazy load", wait(lambda: pg.locator(".pk-th[src]").count() > 0))
    pg.screenshot(path=str(OUT / "popup-picker.png"))
    pg.locator("#pk-more").click()
    check("show more reveals the rest", pg.locator(".pk-row").count() == 45)
    pg.locator("#go").click()
    body = {}
    if wait(lambda: any(isinstance(l, dict) and l["path"].endswith("/download") for l in S.log)):
        body = [l for l in S.log if isinstance(l, dict) and l["path"].endswith("/download")][-1]["body"]
    check("picked ids sent", len(body.get("video_ids", [])) == 2 and body.get("kind") == "video", body)
    check("picker closes after sending", wait(lambda: pg.locator("#picker").is_hidden()))
    check("result note shown", "2 queued" in pg.locator("#msg").inner_text(), pg.locator("#msg").inner_text())
    shut(pg)

    # 5. a crashed server is explained
    S.crash_system = True
    pg = popup()
    check("500 explained", wait(lambda: "server hit an error" in pg.locator("#msg").inner_text().lower()), pg.locator("#msg").inner_text())
    S.crash_system = False; shut(pg)

    # 6. wrong password is reported and the stream does not hammer the server
    bg.evaluate("chrome.storage.local.set({password:'nope'})")
    pg = popup()
    check("wrong password reported", wait(lambda: "wrong password" in pg.locator("#msg").inner_text().lower()), pg.locator("#msg").inner_text())
    shut(pg); bg.evaluate("chrome.storage.local.set({password:'pw'})")

    # 7. options page
    op = ctx.new_page(); op.goto(base + "options.html")
    check("options shows notify and extras", op.locator("#xs button").count() == 4 and op.locator("#notify button").count() == 2)
    op.locator("#xs button[data-v=thumb]").click()
    check("default extra saved", wait(lambda: "thumb" in bg.evaluate("chrome.storage.local.get('extras')").get("extras", [])))
    op.locator("#notify button[data-v=off]").click()
    check("notify can be switched off", wait(lambda: bg.evaluate("chrome.storage.local.get('notify')").get("notify") is False))
    op.set_viewport_size({"width": 760, "height": 1300}); op.screenshot(path=str(OUT / "options.png"), full_page=True)
    br.close()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed"); sys.exit(1 if bad else 0)
