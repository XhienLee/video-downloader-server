/* Shared by the popup, the options page and the background worker.
   Talks to the real Stashd API: /api/v1/*, HTTP Basic auth (password only, user name ignored). */
(function (g) {
  "use strict";
  const ext = g.browser || g.chrome;
  const DEFAULTS = { server: "", password: "", kind: "video", vq: "1080p", aq: "mp3" };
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

  const getCfg = async () => ({ ...DEFAULTS, ...(await ext.storage.local.get(Object.keys(DEFAULTS))) });
  const setCfg = (patch) => ext.storage.local.set(patch);

  function normalizeServer(input) {
    let s = (input || "").trim();
    if (!s) throw new StashdError({ code: "bad_server", title: "Enter the server address", message: "For example http://127.0.0.1:8000" });
    if (!/^https?:\/\//i.test(s)) s = (/^(localhost|127\.|192\.168\.|10\.|\[?::1)/.test(s) ? "http://" : "https://") + s;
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
    const headers = {};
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

  g.Stashd = {
    DEFAULTS, StashdError, getCfg, setCfg, normalizeServer, originPattern, hasAccess, isLocalish, authHeader, classify,
    isActive: (j) => !ACTIVE_OFF.has(j.state),
    system: async () => (await call("/system")).data,
    listJobs: async () => (await call("/jobs")).data,
    createJob: async ({ url, kind, quality }) => { const r = await call("/jobs", { method: "POST", body: { url, kind, quality } }); return { job: r.data, created: r.status === 201 }; },
    addChannel: async (url) => (await call("/channels", { method: "POST", body: { url } })).data,
    retry: async (id) => (await call(`/jobs/${id}/retry`, { method: "POST" })).data,
    cancel: async (id) => (await call(`/jobs/${id}/cancel`, { method: "POST" })).data,
    remove: async (id) => { await call(`/jobs/${id}`, { method: "DELETE" }); },
    async thumbUrl(id) {
      const r = await send(`/jobs/${id}/thumb`);
      if (!r.ok) return null;
      return URL.createObjectURL(await r.blob());
    },
    async saveFile(id) {
      const cfg = await getCfg();
      const url = `${cfg.server}/api/v1/jobs/${id}/file`;
      const auth = authHeader(cfg.password);
      try { await ext.downloads.download({ url, headers: auth ? [{ name: "Authorization", value: auth }] : undefined }); }
      catch { await ext.tabs.create({ url }); }   // falls back to the browser’s own sign-in box
    },
    async openServer() { const c = await getCfg(); if (c.server) await ext.tabs.create({ url: c.server }); },
  };
})(globalThis);
