/* Right-click sending, toolbar badge, finish notifications, and a poll that only runs while something is downloading. */
if (typeof importScripts === "function") importScripts("api.js");
const ext = globalThis.browser || globalThis.chrome;
const POLL = "stashd-poll";
let popupsOpen = 0, notifBound = false;

ext.runtime.onInstalled.addListener(() => {
  ext.contextMenus.removeAll(() => {
    ext.contextMenus.create({ id: "send-link", title: "Send link to Stashd", contexts: ["link"] });
    ext.contextMenus.create({ id: "send-page", title: "Send this page to Stashd", contexts: ["page", "video"] });
  });
  poll();
});
ext.runtime.onStartup.addListener(poll);

/* While the popup is open it shows progress itself, so finish notifications stay quiet. */
ext.runtime.onConnect.addListener((p) => {
  if (p.name !== "popup") return;
  popupsOpen++;
  p.onDisconnect.addListener(() => { popupsOpen = Math.max(0, popupsOpen - 1); });
});

ext.contextMenus.onClicked.addListener(async (info) => {
  const url = info.menuItemId === "send-link" ? info.linkUrl : info.pageUrl;
  await flash(await quickSend(url));
});

ext.runtime.onMessage.addListener((m) => { if (m && m.type === "poll") poll(); });
ext.alarms.onAlarm.addListener((a) => { if (a.name === POLL) poll(); });

/* The notifications permission is optional, so its events are bound once it exists. */
function bindNotifications() {
  if (notifBound || !ext.notifications) return;
  notifBound = true;
  ext.notifications.onClicked.addListener(async (id) => {
    ext.notifications.clear(id);
    try { await ext.action.openPopup(); } catch { await Stashd.openServer(); }
  });
  ext.notifications.onButtonClicked.addListener(async (id) => {
    const [, jid, kind] = id.split(":");
    ext.notifications.clear(id);
    if (jid) await Stashd.saveFile(jid, kind === "z");
  });
}
bindNotifications();
if (ext.permissions.onAdded) ext.permissions.onAdded.addListener(bindNotifications);

async function quickSend(url) {
  try {
    const cfg = await Stashd.getCfg();
    let allowAny = false;
    try { allowAny = !!(await Stashd.system()).allow_any_site; } catch { /* server away: the send below reports it */ }
    const c = Stashd.classify(url, allowAny);
    if (c.type === "none" || c.type === "unsupported") throw new Stashd.StashdError({ title: "Not a supported page", message: "Stashd takes YouTube, TikTok, Instagram and Facebook links." });
    const kind = cfg.kind, quality = kind === "audio" ? cfg.aq : cfg.vq;
    if (c.type === "channel") await Stashd.addChannel(url);
    else await Stashd.createJob({ url, kind, quality, extras: cfg.extras });
    poll();
    return { ok: true, text: c.type === "channel" ? "Channel added" : "Queued" };
  } catch (e) { return { ok: false, text: e.title || "Failed", detail: e.message }; }
}

async function flash({ ok, text, detail }) {
  await ext.action.setBadgeBackgroundColor({ color: ok ? "#1b7a43" : "#b3261e" });
  await ext.action.setBadgeText({ text: ok ? "✓" : "!" });
  await ext.action.setTitle({ title: ok ? `Stashd: ${text}` : `Stashd: ${text}. ${detail || ""}` });
  setTimeout(poll, 2500);
}

/* Tell the person about jobs that went from active to finished since the last look. */
async function announce(jobs, cfg) {
  const { seen } = await ext.storage.local.get("seen");
  const next = {};
  jobs.forEach((j) => { next[j.id] = j.state; });
  await ext.storage.local.set({ seen: next });
  if (!seen || !cfg.notify || popupsOpen || !ext.notifications) return;   // first run only records the starting point
  for (const j of jobs) {
    const before = seen[j.id];
    if (!before || ["done", "failed", "cancelled", "expired"].includes(before)) continue;
    if (j.state !== "done" && j.state !== "failed") continue;
    const ok = j.state === "done", zip = ok && j.extras && j.extras.length;
    const opts = {
      type: "basic", iconUrl: ext.runtime.getURL("icons/128.png"),
      title: ok ? "Download ready" : "Download failed",
      message: (j.title || j.site_name || "A video") + (ok ? "" : j.error ? `. ${j.error.title}` : ""),
    };
    const id = `job:${j.id}:${zip ? "z" : "f"}`;
    try { await ext.notifications.create(id, ok ? { ...opts, buttons: [{ title: zip ? "Save ZIP" : "Save file" }] } : opts); }
    catch { try { await ext.notifications.create(id, opts); } catch { /* notifications blocked by the system */ } }   // Firefox has no buttons
  }
}

async function poll() {
  let active = 0, cfg = {};
  try {
    cfg = await Stashd.getCfg();
    if (cfg.server && (await Stashd.hasAccess(cfg.server))) {
      const jobs = await Stashd.listJobs();
      active = jobs.filter(Stashd.isActive).length;
      await announce(jobs, cfg);
    }
  } catch { /* server away: just clear the badge */ }
  await ext.action.setBadgeBackgroundColor({ color: "#0a6c78" });
  await ext.action.setBadgeText({ text: active ? String(active) : "" });
  await ext.action.setTitle({ title: active ? `Stashd: ${active} in progress` : "Send to Stashd" });
  if (active) ext.alarms.create(POLL, { delayInMinutes: 0.5 });
  else if (cfg.notify) ext.alarms.create(POLL, { delayInMinutes: 5 });   // keep watching so jobs started elsewhere also notify
  else ext.alarms.clear(POLL);
}
