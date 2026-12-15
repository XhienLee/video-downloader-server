/* Test-only stand-in for the browser extension APIs. State lives in localStorage so the popup page and the background page share it. */
(() => {
  const KEY = "__shim", bc = new BroadcastChannel("shim");
  const load = () => JSON.parse(localStorage.getItem(KEY) || "{}"), save = (o) => localStorage.setItem(KEY, JSON.stringify(o));
  const bump = (k, v) => { const s = load(); (s["_" + k] = s["_" + k] || []).push(v); save(s); };
  const ev = () => { const l = []; return { addListener: (f) => l.push(f), _fire: (...a) => l.forEach((f) => f(...a)) }; };
  const onMessage = ev(), onConnect = ev(), ports = {};
  bc.onmessage = ({ data: d }) => {
    if (d.t === "msg") onMessage._fire(d.m, {}, () => {});
    if (d.t === "connect") { const p = { name: d.name, onDisconnect: ev() }; ports[d.id] = p; onConnect._fire(p); }
    if (d.t === "disconnect" && ports[d.id]) ports[d.id].onDisconnect._fire();
  };
  const cid = Math.random().toString(36).slice(2);
  addEventListener("pagehide", () => bc.postMessage({ t: "disconnect", id: cid }));
  window.chrome = {
    storage: { local: {
      get: async (k) => { const s = load(); const ks = k == null ? Object.keys(s) : Array.isArray(k) ? k : [k], o = {}; ks.forEach((x) => { if (x in s && !x.startsWith("_")) o[x] = s[x]; }); return o; },
      set: async (o) => save({ ...load(), ...o }),
      remove: async (k) => { const s = load(); [].concat(k).forEach((x) => delete s[x]); save(s); } } },
    permissions: { contains: async () => true, request: async () => true, remove: async () => true, onAdded: ev() },
    tabs: { query: async (i) => (i && i.active ? [window.__tab] : window.__tabs || []), create: async (o) => bump("tabsCreate", o) },
    runtime: { sendMessage: async (m) => { bc.postMessage({ t: "msg", m }); }, onMessage, onConnect, onInstalled: ev(), onStartup: ev(),
      connect: ({ name }) => { bc.postMessage({ t: "connect", name, id: cid }); return {}; },
      getURL: (p) => location.origin + "/" + p, openOptionsPage: () => bump("opts", 1) },
    action: { setBadgeText: async ({ text }) => bump("badge", text), setBadgeBackgroundColor: async () => {}, setTitle: async () => {}, openPopup: async () => bump("openPopup", 1) },
    alarms: { create: (n) => bump("alarm", n), clear: () => {}, onAlarm: ev() },
    notifications: { create: async (id, o) => { bump("notifs", { id, o }); return id; }, clear: () => {}, onClicked: ev(), onButtonClicked: ev() },
    contextMenus: { removeAll: (cb) => cb && cb(), create: () => {}, onClicked: ev() },
    downloads: { download: async (o) => bump("downloads", o) },
  };
})();
