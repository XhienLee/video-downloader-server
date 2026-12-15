#!/usr/bin/env python3
"""Stashd Sender builder: a small local page for building the Chrome and Firefox packages.

  python builder.py            opens http://127.0.0.1:<port> in your browser
  python builder.py --no-open  just prints the address

Uses only the Python standard library. Listens on 127.0.0.1 only.
"""
import argparse, json, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import build as B

PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stashd Sender builder</title><style>
:root{--bg:#eaf4f2;--s:#fff;--ink:#12201f;--ink2:#51676a;--line:#c4d8d4;--t:#0f766e;--soft:#d8efeb;--bad:#b3261e;--r:16px;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--bg:#0c1615;--s:#142322;--ink:#e8f3f1;--ink2:#9db6b3;--line:#2c4542;--t:#14a79b;--soft:#16342f;--bad:#ff918a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
.w{max-width:40rem;margin:0 auto;padding:2rem 1rem 3rem}h1{font-size:1.6rem;margin:0 0 .25rem;letter-spacing:-.02em}
p.lead{margin:0 0 1.5rem;color:var(--ink2)}
.card{background:var(--s);border-radius:var(--r);padding:1.2rem 1.3rem;margin-bottom:1rem;box-shadow:0 1px 2px #0001,0 4px 14px #0001}
h2{font-size:.78rem;text-transform:uppercase;letter-spacing:.07em;color:var(--ink2);margin:0 0 .7rem}
label.opt{display:flex;gap:.7rem;align-items:flex-start;padding:.65rem .75rem;border:1.5px solid var(--line);border-radius:12px;margin-bottom:.5rem;cursor:pointer}
label.opt:has(input:checked){border-color:var(--t);background:var(--soft)}
label.opt input{margin-top:.3rem;accent-color:var(--t)}label.opt b{display:block}label.opt span{color:var(--ink2);font-size:.88rem}
.f{margin-bottom:.9rem}.f label{display:block;font-weight:700;margin-bottom:.25rem}
input[type=text]{width:100%;min-height:42px;padding:0 .8rem;border:1.5px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);font:inherit}
input[type=text]:focus-visible{outline:3px solid var(--soft);border-color:var(--t)}
.h{font-size:.85rem;color:var(--ink2);margin:.25rem 0 0}
button.go{width:100%;min-height:52px;border:0;border-radius:999px;background:var(--t);color:#fff;font-weight:700;font-size:1.05rem;font-family:inherit;cursor:pointer}
button.go:disabled{opacity:.55;cursor:wait}
#err{color:var(--bad);font-weight:700;margin:.8rem 0 0}
.res{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.7rem 0;border-top:1.5px solid var(--line)}.res:first-of-type{border-top:0}
.res a{display:inline-block;padding:.45rem .9rem;border-radius:999px;background:var(--t);color:#fff;text-decoration:none;font-weight:700;white-space:nowrap}
.res small{display:block;color:var(--ink2)}.res code{font-size:.82rem;color:var(--ink2);word-break:break-all}
ol{margin:.3rem 0 0;padding-left:1.2rem;color:var(--ink2)}li{margin:.25rem 0}
</style></head><body><div class="w">
<h1>Stashd Sender builder</h1><p class="lead">Builds the Chrome/Edge and Firefox packages from your source folder.</p>
<form id="f">
<div class="card"><h2>Browsers</h2>
<label class="opt"><input type="checkbox" name="t" value="chrome" checked><div><b>Chrome / Edge / Brave</b><span>Manifest V3 service worker. Chrome 116+.</span></div></label>
<label class="opt"><input type="checkbox" name="t" value="firefox" checked><div><b>Firefox</b><span>Manifest V3 background scripts. Firefox 128+.</span></div></label></div>
<div class="card"><h2>Design</h2><div id="themes"></div></div>
<div class="card"><h2>Details (optional)</h2>
<div class="f"><label for="v">Version</label><input id="v" type="text" placeholder="keep the one in the manifest" autocomplete="off"><p class="h">For example 0.3.2. Browsers want a higher number for every update you publish.</p></div>
<div class="f"><label for="g">Firefox add-on ID</label><input id="g" type="text" placeholder="stashd-sender@yourname.example" autocomplete="off"><p class="h">Only needed to publish on addons.mozilla.org or to keep settings across reinstalls.</p></div>
<div class="f" style="margin:0"><label for="k">Toolbar shortcut</label><input id="k" type="text" placeholder="Alt+Shift+S" autocomplete="off"></div></div>
<button class="go" id="go" type="submit">Build</button><p id="err" role="alert" hidden></p></form>
<div class="card" id="out" hidden style="margin-top:1rem"><h2>Ready</h2><div id="rows"></div>
<h2 style="margin-top:1rem">Install it to try it</h2><ol>
<li><b>Chrome/Edge:</b> open <code>chrome://extensions</code>, turn on Developer mode, Load unpacked, pick the <b>chrome</b> folder shown above.</li>
<li><b>Firefox:</b> open <code>about:debugging</code>, This Firefox, Load Temporary Add-on, pick <b>manifest.json</b> inside the <b>firefox</b> folder.</li></ol></div>
</div><script>
const $=s=>document.querySelector(s);
fetch('/info').then(r=>r.json()).then(d=>{$('#themes').innerHTML=d.themes.map(t=>`<label class="opt"><input type="radio" name="d" value="${t.id}" ${t.id===d.default?'checked':''}><div><b>${t.title}</b><span>${t.desc}</span></div></label>`).join('')});
$('#f').addEventListener('submit',async e=>{e.preventDefault();const b=$('#go'),er=$('#err');er.hidden=true;b.disabled=true;b.textContent='Building…';
 const body={targets:[...document.querySelectorAll('[name=t]:checked')].map(x=>x.value),design:(document.querySelector('[name=d]:checked')||{}).value,version:$('#v').value.trim(),firefox_id:$('#g').value.trim(),shortcut:$('#k').value.trim()};
 try{const r=await fetch('/build',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw new Error(d.error||'Build failed');
  $('#rows').innerHTML=d.results.map(x=>`<div class="res"><div><b>${x.target==='chrome'?'Chrome / Edge':'Firefox'}</b> ${x.version} · ${x.kb} KB<small>Folder: <code>${x.folder.replace(/</g,'&lt;')}</code></small>${x.notes.map(n=>`<small>Note: ${n.replace(/</g,'&lt;')}</small>`).join('')}</div><a href="/dl/${encodeURIComponent(x.zip)}" download>Download .zip</a></div>`).join('');$('#out').hidden=false;$('#out').scrollIntoView({behavior:'smooth'})}
 catch(x){er.textContent=x.message;er.hidden=false}finally{b.disabled=false;b.textContent='Build'}});
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json", extra=()):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra: self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)

    def _local(self):  # only talk to our own page
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._local(): return self._send(403, {"error": "local only"})
        if self.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if self.path == "/info":
            ts = [{"id": t, "title": B.THEME_INFO.get(t, t).split(":")[0], "desc": B.THEME_INFO.get(t, "").split(": ", 1)[-1]} for t in B.themes()]
            return self._send(200, {"themes": ts, "default": B.DEFAULT_THEME})
        if self.path.startswith("/dl/"):
            from urllib.parse import unquote
            name = unquote(self.path[4:])
            f = B.OUT / name
            if "/" in name or "\\" in name or not name.endswith(".zip") or not f.is_file():
                return self._send(404, {"error": "not found"})
            return self._send(200, f.read_bytes(), "application/zip", [("Content-Disposition", f'attachment; filename="{name}"')])
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._local() or self.path != "/build": return self._send(403, {"error": "local only"})
        origin = self.headers.get("Origin")
        if origin and origin.split("://", 1)[-1].split(":")[0] not in ("127.0.0.1", "localhost"):
            return self._send(403, {"error": "bad origin"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(min(n, 10_000)) or b"{}")
            res = B.build(req.get("targets") or [], req.get("design") or B.DEFAULT_THEME,
                          (req.get("version") or "").strip() or None, (req.get("firefox_id") or "").strip() or None,
                          (req.get("shortcut") or "").strip() or None)
            self._send(200, {"results": res})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": f"Build failed: {e}"})


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--no-open", action="store_true"); ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"Stashd Sender builder running at {url}\nPress Ctrl+C to stop.")
    if not a.no_open: threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: print("\nStopped.")


if __name__ == "__main__":
    main()
