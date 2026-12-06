/* Right-click sending, toolbar badge, and a poll that only runs while something is downloading. */
if (typeof importScripts === "function") importScripts("api.js");
const ext = globalThis.browser || globalThis.chrome;
const POLL = "stashd-poll";

ext.runtime.onInstalled.addListener(() => {
  ext.contextMenus.removeAll(() => {
    ext.contextMenus.create({ id: "send-link", title: "Send link to Stashd", contexts: ["link"] });
    ext.contextMenus.create({ id: "send-page", title: "Send this page to Stashd", contexts: ["page", "video"] });
  });
  poll();
});
ext.runtime.onStartup.addListener(poll);

ext.contextMenus.onClicked.addListener(async (info) => {
  const url = info.menuItemId === "send-link" ? info.linkUrl : info.pageUrl;
  await flash(await quickSend(url));
});

ext.runtime.onMessage.addListener((m) => { if (m && m.type === "poll") poll(); });
ext.alarms.onAlarm.addListener((a) => { if (a.name === POLL) poll(); });

async function quickSend(url) {
  try {
    const cfg = await Stashd.getCfg();
    const c = Stashd.classify(url, true);
    if (c.type === "none" || c.type === "unsupported") throw new Stashd.StashdError({ title: "Not a supported page", message: "Stashd takes YouTube, TikTok, Instagram and Facebook links." });
    const kind = cfg.kind, quality = kind === "audio" ? cfg.aq : cfg.vq;
    if (c.type === "channel") await Stashd.addChannel(url);
    else await Stashd.createJob({ url, kind, quality });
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

async function poll() {
  let active = 0;
  try {
    const cfg = await Stashd.getCfg();
    if (cfg.server && (await Stashd.hasAccess(cfg.server))) active = (await Stashd.listJobs()).filter(Stashd.isActive).length;
  } catch { /* server away: just clear the badge */ }
  await ext.action.setBadgeBackgroundColor({ color: "#0a6c78" });
  await ext.action.setBadgeText({ text: active ? String(active) : "" });
  await ext.action.setTitle({ title: active ? `Stashd: ${active} in progress` : "Send to Stashd" });
  if (active) ext.alarms.create(POLL, { delayInMinutes: 0.5 }); else ext.alarms.clear(POLL);
}
