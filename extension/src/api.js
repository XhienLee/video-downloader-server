/* Shared by the popup, the options page and the background worker.
   Talks to the real Stashd API: /api/v1/*, HTTP Basic auth (password only, user name ignored). */
(function (g) {
  "use strict";
  const ext = g.browser || g.chrome;
  const DEFAULTS = { server: "", password: "", kind: "video", vq: "1080p", aq: "mp3", extras: [], notify: false, rememberPw: false };
  const EXTRAS = [["subs", "Subtitles"], ["thumb", "Thumbnail"], ["description", "Description"], ["meta", "Info"]];
  const SITES = [
    { id: "youtube", name: "YouTube", domains: ["youtube.com", "youtu.be", "youtube-nocookie.com"] },
    { id: "tiktok", name: "TikTok", domains: ["tiktok.com"] },
    { id: "instagram", name: "Instagram", domains: ["instagram.com"] },
    { id: "facebook", name: "Facebook", domains: ["facebook.com", "fb.watch"] },
  ];
  const IG_RESERVED = new Set(["p", "reel", "reels", "tv", "stories", "explore", "accounts", "direct", "about", "legal"]);
  const ACTIVE_OFF = new Set(["done", "failed", "cancelled", "expired"]);

  class StashdError extends Error {
    constructor(o) { super(o.message || o.title); Object.assign(this, o); }
  }

  /* The password stays in memory only (storage.session, which the browser clears when it closes, so you type it
     again next time) unless "Remember password" is turned on. Then it is kept on disk in storage.local.
     Someone who already saved a password before this was optional keeps it remembered until they turn it off. */
  const session = () => ext.storage.session || null;
  async function getCfg() {
    const local = await ext.storage.local.get(Object.keys(DEFAULTS));
    let password = local.password || "";
    if (!password && session()) { try { password = (await session().get("password")).password || ""; } catch { /* no session storage */ } }
    const rememberPw = "rememberPw" in local ? local.rememberPw === true : Boolean(local.password);
    return { ...DEFAULTS, ...local, password, rememberPw };
  }
  async function setCfg(patch) {
    patch = { ...patch };
    const cur = await getCfg();
    const remember = "rememberPw" in patch ? patch.rememberPw === true : cur.rememberPw === true;
    if ("password" in patch || "rememberPw" in patch) {
      const pw = "password" in patch ? patch.password : cur.password;
      delete patch.password;
      if (remember || !session()) { patch.password = pw; if (session()) await session().remove("password"); }
      else { await session().set({ password: pw }); await ext.storage.local.remove("password"); }
    }
    return ext.storage.local.set(patch);
  }

  // the whole host part (not just its start) must be localhost or a private address, so 10.example.com gets https
  const PRIVATE_HOST = /^(localhost|127(\.\d+){3}|10(\.\d+){3}|192\.168(\.\d+){2}|172\.(1[6-9]|2\d|3[01])(\.\d+){2}|\[::1\])(:\d+)?(\/|$)/i;

  function normalizeServer(input) {
    let s = (input || "").trim();
    if (!s) throw new StashdError({ code: "bad_server", title: "Enter the server address", message: "For example http://127.0.0.1:8000" });
    if (!/^https?:\/\//i.test(s)) s = (PRIVATE_HOST.test(s) ? "http://" : "https://") + s;
    let u;
    try { u = new URL(s); } catch { throw new StashdError({ code: "bad_server", title: "That address doesn’t look right", message: "Use the form http://host:port" }); }
    return u.origin;
  }
  const originPattern = (server) => { const u = new URL(server); return `${u.protocol}//${u.hostname}/*`; };
  const hasAccess = (server) => ext.permissions.contains({ origins: [originPattern(server)] });
  const isLocalish = (server) => /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)/.test(new URL(server).hostname);

  function authHeader(password) {
    if (!password) return null;
    const bytes = new TextEncoder().encode(":" + password);   // user name is ignored by the server
    let bin = ""; bytes.forEach((b) => (bin += String.fromCharCode(b)));
    return "Basic " + btoa(bin);
  }

  async function send(path, { method = "GET", body, cfg } = {}) {
    cfg = cfg || (await getCfg());
    if (!cfg.server) throw new StashdError({ code: "not_configured", title: "Not connected", message: "Add your server address in settings." });
    if (!(await hasAccess(cfg.server)))
      throw new StashdError({ code: "no_access", title: "Access not granted", message: `Allow the extension to talk to ${new URL(cfg.server).host} in settings.` });
    const headers = { "X-Stashd-Client": "sender" };   // tells the server this call comes from this extension, not another one
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const auth = authHeader(cfg.password);
    if (auth) headers.Authorization = auth;
    let r;
    try {
      r = await fetch(cfg.server + "/api/v1" + path, { method, headers, cache: "no-store", signal: AbortSignal.timeout(15000), body: body === undefined ? undefined : JSON.stringify(body) });
    } catch {
      throw new StashdError({ code: "unreachable", title: "Can’t reach the server", message: `Nothing answered at ${cfg.server}. Is Stashd running?`, retryable: true });
    }
    if (r.status === 401)
      throw new StashdError({ code: "auth", status: 401, title: cfg.password ? "Wrong password" : "Password required",
        message: cfg.password ? "The server rejected the saved password. Check it in settings." : "This server asks for a password. Add it in settings." });
    return r;
  }

  async function call(path, opts) {
    const r = await send(path, opts);
    if (r.status === 204) return { data: null, status: 204 };
    const text = await r.text();
    let data = null;
    try { data = JSON.parse(text); } catch { /* plain-text reply */ }
    if (!r.ok) {
      const e = data && data.error;
      if (!e && r.status >= 500)
        throw new StashdError({ code: "server_crash", status: r.status, title: "The server hit an error", message: "Stashd crashed while handling this. Its log window or docker logs will show why.", retryable: true });
      throw new StashdError(e ? { ...e, status: r.status } : {
        code: "http_" + r.status, status: r.status, title: r.status === 429 ? "Slow down" : "Request failed",
        message: typeof data?.detail === "string" ? data.detail : (text.slice(0, 160) || "HTTP " + r.status) });
    }
    return { data, status: r.status };
  }

  function classify(raw, allowAny) {
    let u;
    try { u = new URL(raw); } catch { return { type: "none" }; }
    if (!/^https?:$/.test(u.protocol)) return { type: "none" };
    const host = u.hostname.toLowerCase().replace(/\.$/, "");
    const site = SITES.find((s) => s.domains.some((d) => host === d || host.endsWith("." + d)));
    if (!site) return allowAny ? { type: "video", site: "other", name: "Other site", host } : { type: "unsupported", host };
    const p = u.pathname.replace(/\/+$/, "") || "/";
    let channel = false;
    if (site.id === "youtube") channel = /^\/(@[^/]+(\/(videos|shorts|streams|featured))?|channel\/[^/]+|c\/[^/]+|user\/[^/]+|playlist)$/.test(p);
    if (site.id === "tiktok") channel = /^\/@[^/]+$/.test(p);
    if (site.id === "instagram") { const m = /^\/([A-Za-z0-9._]+)$/.exec(p); channel = !!m && !IG_RESERVED.has(m[1]); }
    if (p === "/" ) return { type: "unsupported", host, site: site.id, name: site.name, reason: "home" };
    return { type: channel ? "channel" : "video", site: site.id, name: site.name, host };
  }

  const clean = (extras) => EXTRAS.map((e) => e[0]).filter((k) => (extras || []).includes(k));

  /* Server-sent events over fetch, because EventSource cannot send the password header. */
  async function stream(onEvent, signal) {
    const cfg = await getCfg();
    if (!cfg.server || !(await hasAccess(cfg.server))) throw new StashdError({ code: "no_access", title: "Access not granted", message: "Allow access in settings." });
    const headers = { Accept: "text/event-stream" }, auth = authHeader(cfg.password);
    if (auth) headers.Authorization = auth;
    const r = await fetch(cfg.server + "/api/v1/events", { headers, signal, cache: "no-store" });
    if (!r.ok || !r.body) throw new StashdError({ code: r.status === 401 ? "auth" : "stream", title: "Live updates unavailable", message: "HTTP " + r.status });
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    onEvent("open", null);
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buf += dec.decode(value, { stream: true });
      let m;
      while ((m = /\r?\n\r?\n/.exec(buf))) {
        const block = buf.slice(0, m.index); buf = buf.slice(m.index + m[0].length);
        let ev = "message", data = "";
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (data) { try { onEvent(ev, JSON.parse(data)); } catch { /* skip a bad frame */ } }
      }
    }
  }

  async function blobUrl(path) {
    const r = await send(path);
    return r.ok ? URL.createObjectURL(await r.blob()) : null;
  }

  g.Stashd = {
    DEFAULTS, EXTRAS, StashdError, getCfg, setCfg, normalizeServer, originPattern, hasAccess, isLocalish, authHeader, classify, stream,
    isActive: (j) => !ACTIVE_OFF.has(j.state),
    system: async () => (await call("/system")).data,
    listJobs: async () => (await call("/jobs")).data,
    createJob: async ({ url, kind, quality, extras }) => { const r = await call("/jobs", { method: "POST", body: { url, kind, quality, extras: clean(extras) } }); return { job: r.data, created: r.status === 201 }; },
    createBulk: async ({ urls, kind, quality, extras }) => {
      const out = { created: 0, existing: 0, failed: 0, firstError: null };
      for (let i = 0; i < urls.length; i += 50) {
        const r = (await call("/jobs/bulk", { method: "POST", body: { urls: urls.slice(i, i + 50), kind, quality, extras: clean(extras) } })).data;
        for (const x of r.results) {
          if (x.error) { out.failed++; out.firstError = out.firstError || x.error; } else if (x.created) out.created++; else out.existing++;
        }
      }
      return out;
    },
    addChannel: async (url) => (await call("/channels", { method: "POST", body: { url } })).data,
    channelMore: async (id) => (await call(`/channels/${id}/refresh`, { method: "POST", body: { more: true } })).data,
    channelDownload: async (id, video_ids, { kind, quality, extras }) => (await call(`/channels/${id}/download`, { method: "POST", body: { video_ids, kind, quality, extras: clean(extras) } })).data,
    retry: async (id) => (await call(`/jobs/${id}/retry`, { method: "POST" })).data,
    cancel: async (id) => (await call(`/jobs/${id}/cancel`, { method: "POST" })).data,
    remove: async (id) => { await call(`/jobs/${id}`, { method: "DELETE" }); },
    thumbUrl: (id) => blobUrl(`/jobs/${id}/thumb`),
    videoThumbUrl: (vid) => blobUrl(`/channel-videos/${vid}/thumb`),
    async saveFile(id, zip) {
      const cfg = await getCfg();
      const url = `${cfg.server}/api/v1/jobs/${id}/${zip ? "zip" : "file"}`;
      const auth = authHeader(cfg.password);
      try { await ext.downloads.download({ url, headers: auth ? [{ name: "Authorization", value: auth }] : undefined }); }
      catch { await ext.tabs.create({ url }); }   // falls back to the browser’s own sign-in box
    },
    async openServer() { const c = await getCfg(); if (c.server) await ext.tabs.create({ url: c.server }); },
  };
})(globalThis);
