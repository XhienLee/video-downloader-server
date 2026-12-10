"""Small stand-in for the Stashd API (same routes, shapes and auth), for exercising the extension."""
import base64, json, queue, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
PASSWORD = "pw"

class State:
    def __init__(self):
        self.jobs, self.subs, self.log = {}, [], []
        self.crash_system = False
        self.lock = threading.Lock()
        self.chan = {"id": "c" * 32, "name": "Test Channel", "site": "youtube", "site_name": "YouTube", "url": "https://www.youtube.com/@creator",
                     "can_more": True, "videos": []}
        self.reset_channel()
    def reset_channel(self):
        v = []
        for i in range(45):
            v.append({"id": f"{i:032x}", "url": f"https://www.youtube.com/watch?v=vid{i}", "title": f"Channel video number {i}", "duration": 60 + i * 7,
                      "upload_date": "20260101", "views": 10, "thumb": True, "state": "done" if i == 1 else ("downloading" if i == 2 else "new"), "stage": None, "percent": 0,
                      "job_id": None, "size_bytes": None, "kind": None, "quality": None, "kept": False})
        self.chan["videos"] = v
    def publish(self, ev, data):
        for q in list(self.subs):
            q.put((ev, data))
    def public(self, j):
        return j
    def new_job(self, url, kind, quality, extras):
        jid = uuid.uuid4().hex
        j = {"id": jid, "title": "Video " + url[-6:], "site": "youtube", "site_name": "YouTube", "kind": kind, "quality": quality, "state": "queued", "stage": "queued",
             "percent": 0, "bytes": 0, "total": None, "speed_bps": None, "eta_s": None, "size_bytes": None, "filename": None, "thumb": True, "attempt": 1, "error": None,
             "url": url, "kept": False, "extras": extras, "created_at": time.time(), "expires_at": time.time() + 99999}
        self.jobs[jid] = j
        self.publish("job", j)
        return j
    def set(self, jid, **kw):
        j = self.jobs[jid]; j.update(kw); self.publish("job", j)

S = State()

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Access-Control-Allow-Headers", "authorization, content-type, x-stashd-client")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        super().end_headers()
    def do_OPTIONS(self):
        self.send_response(204); self.send_header("Content-Length", "0"); self.end_headers()
    def _auth(self):
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            if base64.b64decode(h[6:]).decode().partition(":")[2] == PASSWORD: return True
        body = b"Password required"
        self.send_response(401); self.send_header("WWW-Authenticate", 'Basic realm="Stashd"'); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        return False
    def _json(self, data, code=200):
        b = json.dumps(data).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")
    def do_GET(self):
        if not self._auth(): return
        p = self.path.split("?")[0]
        if p == "/api/v1/system":
            if S.crash_system:
                b = b"Internal Server Error"; self.send_response(500); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            return self._json({"workers": {"busy": 0, "total": 2}, "engine": {"name": "demo", "version": "demo"}, "allow_any_site": False})
        if p == "/api/v1/jobs": return self._json(list(S.jobs.values()))
        if p == "/api/v1/events":
            S.log.append("events-open")
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-cache"); self.end_headers()
            q = queue.Queue(); S.subs.append(q)
            try:
                self.wfile.write(b"retry: 3000\n\n"); self.wfile.flush()
                while True:
                    try: ev, data = q.get(timeout=5)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n"); self.wfile.flush(); continue
                    self.wfile.write(f"event: {ev}\ndata: {json.dumps(data)}\n\n".encode()); self.wfile.flush()
            except Exception: pass
            finally:
                if q in S.subs: S.subs.remove(q)
            return
        if "/thumb" in p:
            self.send_response(200); self.send_header("Content-Type", "image/png"); self.send_header("Content-Length", str(len(PNG))); self.end_headers(); self.wfile.write(PNG); return
        if p == "/_test/log": return self._json({"log": S.log})
        self._json({"error": {"code": "not_found", "title": "Not found", "message": "no", "retryable": False}}, 404)
    def do_POST(self):
        if not self._auth(): return
        p = self.path.split("?")[0]; b = self._body()
        S.log.append({"path": p, "body": b})
        if p == "/api/v1/jobs":
            j = S.new_job(b["url"], b.get("kind", "video"), b.get("quality", "1080p"), b.get("extras", []))
            return self._json(j, 201)
        if p == "/api/v1/jobs/bulk":
            res = []
            for u in b["urls"]:
                if "bad" in u: res.append({"url": u, "error": {"code": "unsupported_url", "title": "Unsupported", "message": "no"}})
                else: res.append({"url": u, "created": True, "job": S.new_job(u, b["kind"], b["quality"], b.get("extras", []))})
            return self._json({"results": res, "created": sum(1 for r in res if r.get("created")), "failed": sum(1 for r in res if "error" in r)})
        if p == "/api/v1/channels": return self._json(S.chan)
        if p.endswith("/refresh"): return self._json(S.chan)
        if p.endswith("/download"):
            ids = b.get("video_ids") or []
            return self._json({"queued": len(ids), "existing": 0, "failed": 0, "saved": False})
        if p.endswith("/cancel") or p.endswith("/retry"): return self._json({})
        self._json({}, 404)
    def do_DELETE(self):
        if not self._auth(): return
        self.send_response(204); self.send_header("Content-Length", "0"); self.end_headers()

def serve(port=8765):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
