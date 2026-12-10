"use strict";
const ext = globalThis.browser || globalThis.chrome;
const $ = (s) => document.querySelector(s);
const STAGES = ["Queued", "Extracting", "Downloading", "Processing", "Done"];
const STAGE_IDX = { queued: 0, extracting: 1, downloading: 2, processing: 3 };
const QUALS = { video: [["1080p", "1080p"], ["720p", "720p"], ["480p", "480p"]], audio: [["mp3", "MP3"], ["m4a", "M4A"]] };
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const state = { cfg: null, tab: null, page: null, busy: false, allowAny: false, picker: null, bulk: null, errShown: false };
const byId = new Map(), rows = new Map(), thumbs = new Map(), vthumbs = new Map();
addEventListener("pagehide", () => { for (const m of [thumbs, vthumbs]) for (const u of m.values()) if (u) URL.revokeObjectURL(u); });   // free the thumbnail images
let fresh = null, resetTimer = 0, pickObserver = null;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) { if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v); }
  kids.flat().forEach((c) => c != null && e.append(c));
  return e;
}
function ico(name, cls = "") {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("class", "i " + cls); s.setAttribute("aria-hidden", "true");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", `icons.svg#${name}`);
  s.append(u); return s;
}
const mb = (n) => (n ? (n / 1048576).toFixed(n > 1.07e9 ? 0 : 1) + " MB" : "");
const eta = (s) => (s > 0 ? Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0") + " left" : "");
const qLabel = (j) => (j.kind === "audio" ? j.quality.toUpperCase() : j.quality);
const clock = (s) => { if (!s) return ""; const hh = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = String(Math.floor(s % 60)).padStart(2, "0"); return hh ? `${hh}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`; };
const choice = () => { const c = state.cfg, kind = c.kind; return { kind, quality: kind === "audio" ? c.aq : c.vq, extras: c.extras }; };
const choiceLabel = () => { const c = choice(); return (c.kind === "audio" ? "Audio " + c.quality.toUpperCase() : "Video " + c.quality); };

/* ---------- messages ---------- */
function note(text, kind = "", action) {
  const m = $("#msg");
  state.errShown = false;
  m.replaceChildren();
  if (!text) return;
  const n = h("div", { class: "note " + kind }, ico(kind === "bad" || kind === "warn" ? "alert" : "check"), h("span", { text }));
  if (action) { const b = h("button", { class: "btn sm quiet", text: action.label }); b.onclick = action.run; n.append(b); }
  m.append(n);
}
function showError(e, src = "") {
  const fix = ["auth", "no_access", "not_configured"].includes(e.code);
  note(`${e.title || "Something went wrong"}. ${e.message || ""}`, "bad", fix ? { label: "Settings", run: () => ext.runtime.openOptionsPage() } : null);
  state.errShown = src || true;
  setConn(!["unreachable", "auth"].includes(e.code));
}
function setConn(ok) {
  const c = $("#conn"); c.hidden = false; c.classList.toggle("bad", !ok);
  const host = new URL(state.cfg.server).host;
  $("#host").textContent = ok ? host : "Can’t connect"; c.title = host;
}

/* ---------- ticket + options ---------- */
function paintOptions() {
  const { kind } = state.cfg;
  document.querySelectorAll("#kind button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === kind)));
  const cur = kind === "audio" ? state.cfg.aq : state.cfg.vq;
  $("#qual").replaceChildren(...QUALS[kind].map(([v, l]) => h("button", { "data-v": v, "aria-pressed": String(v === cur), text: l })));
  $("#extras").replaceChildren(...Stashd.EXTRAS.map(([v, l]) => h("button", { "data-v": v, type: "button", "aria-pressed": String(state.cfg.extras.includes(v)), text: l })));
}
function pickedCount() { return state.picker ? state.picker.sel.size : 0; }
function paintPage() {
  const t = state.tab, p = state.page, ok = p.type === "video" || p.type === "channel";
  $("#ptitle").textContent = t?.title || t?.url || "No page open";
  $("#phost").textContent = p.host || "";
  $("#ticket").classList.toggle("no", !ok);
  $("#stub-t").textContent = p.type === "channel" ? "Channel" : p.type === "video" ? p.name : "Not supported";
  $("#stub-i").firstElementChild.setAttribute("href", `icons.svg#${ok ? "check" : "alert"}`);
  const fav = $("#fav");
  if (t?.favIconUrl) { fav.src = t.favIconUrl; fav.hidden = false; fav.onerror = () => (fav.hidden = true); }
  $("#opts").hidden = !ok;
  const go = $("#go"), pk = state.picker;
  go.disabled = !ok || state.busy || (!!pk && pickedCount() === 0);
  if (!go.classList.contains("done")) {
    go.querySelector("use")?.setAttribute("href", state.busy ? "icons.svg#spin" : "icons.svg#tray");
    go.querySelector("svg").classList.toggle("spin", state.busy);
    $("#golbl").textContent = state.busy ? "Sending" : pk ? (pickedCount() ? `Download ${pickedCount()} selected` : "Pick videos below") : p.type === "channel" ? "Add channel and choose videos" : "Send to Stashd";
  }
  $("#tabs-btn").hidden = !!pk || !!state.bulk;
  if (!ok && !$("#msg").firstChild) note(p.reason === "home" ? "Open a video page first, then send it." : "Stashd takes YouTube, TikTok, Instagram and Facebook links.", "warn");
}
function confirmSent(label) {
  const go = $("#go");
  go.classList.add("done"); go.querySelector("use").setAttribute("href", "icons.svg#check"); go.querySelector("svg").classList.remove("spin");
  $("#golbl").textContent = label;
  if (!calm) $("#ticket").animate([{ transform: "none" }, { transform: "translateY(7px) scale(.985)", offset: .35 }, { transform: "none" }], { duration: 520, easing: "cubic-bezier(.16,1,.3,1)" });
  clearTimeout(resetTimer);
  resetTimer = setTimeout(() => { go.classList.remove("done"); paintPage(); }, 1600);
}

async function send() {
  if ($("#go").disabled) return;
  const { page, tab } = state;
  state.busy = true; paintPage(); note("");
  try {
    if (page.type === "channel") {
      if (state.picker) await downloadPicked();
      else openPicker(await Stashd.addChannel(tab.url));
    } else {
      const { job, created } = await Stashd.createJob({ url: tab.url, ...choice() });
      if (created) { fresh = job.id; confirmSent("Sent"); } else note("Already in the queue with these options.", "warn");
      if (!byId.has(job.id)) byId.set(job.id, job);   // a newer event may already have arrived
      renderQueue();
    }
    ext.runtime.sendMessage({ type: "poll" }).catch(() => {});
    setConn(true);
  } catch (e) { showError(e); }
  state.busy = false; paintPage();
}

/* ---------- channel picker ---------- */
const VIDEO_BUSY = new Set(["queued", "extracting", "downloading", "processing"]);
function pickState(v) { return v.state === "done" ? "Downloaded" : VIDEO_BUSY.has(v.state) ? "In queue" : v.state === "failed" ? "Failed" : ""; }
const pickable = (v) => v.state !== "done" && !VIDEO_BUSY.has(v.state);

function openPicker(d) {
  state.picker = { id: d.id, name: d.name, videos: d.videos, canMore: d.can_more, sel: new Set(), shown: 40 };
  renderPicker();
  note(d.videos.length ? "" : "This channel has no videos yet.", d.videos.length ? "" : "warn");
}
function renderPicker() {
  const pk = state.picker, box = $("#picker");
  box.hidden = !pk;
  if (pickObserver) pickObserver.disconnect();
  if (!pk) { $("#pk-list").replaceChildren(); paintPage(); return; }
  const left = pk.videos.filter(pickable).length;
  $("#pk-h").textContent = pk.name || "Channel";
  $("#pk-sub").textContent = `${pk.videos.length} videos, ${left} new`;
  const list = $("#pk-list");
  pickObserver = new IntersectionObserver((es) => es.forEach((en) => {
    if (!en.isIntersecting) return;
    pickObserver.unobserve(en.target);
    const id = en.target.dataset.vid;
    if (vthumbs.has(id)) { en.target.src = vthumbs.get(id); return; }
    Stashd.videoThumbUrl(id).then((u) => { if (u) { vthumbs.set(id, u); en.target.src = u; } }).catch(() => {});
  }), { root: list, rootMargin: "80px" });
  list.replaceChildren(...pk.videos.slice(0, pk.shown).map((v) => {
    const cb = h("input", { type: "checkbox", "aria-label": v.title || "Untitled video" });
    cb.disabled = !pickable(v); cb.checked = pk.sel.has(v.id);
    cb.onchange = () => { cb.checked ? pk.sel.add(v.id) : pk.sel.delete(v.id); paintPage(); };
    const th = h("img", { class: "pk-th", alt: "", "data-vid": v.id });
    if (v.thumb) pickObserver.observe(th);
    const st = pickState(v);
    return h("li", { class: "pk-row" + (cb.disabled ? " off" : "") },
      h("label", {}, cb, th, h("div", { class: "pk-m" }, h("div", { class: "pk-title", text: v.title || "Untitled video" }),
        h("div", { class: "pk-sub" }, [clock(v.duration), st].filter(Boolean).join("   ")))));
  }));
  const more = $("#pk-more");
  if (pk.shown < pk.videos.length) { more.hidden = false; more.textContent = `Show ${Math.min(40, pk.videos.length - pk.shown)} more`; more.dataset.mode = "local"; }
  else if (pk.canMore) { more.hidden = false; more.textContent = "Load older videos from the channel"; more.dataset.mode = "remote"; }
  else more.hidden = true;
  paintPage();
}
async function pickMore() {
  const pk = state.picker, b = $("#pk-more");
  if (b.dataset.mode === "local") { pk.shown += 40; return renderPicker(); }
  b.disabled = true;
  try { const d = await Stashd.channelMore(pk.id); pk.videos = d.videos; pk.canMore = d.can_more; pk.shown += 40; renderPicker(); }
  catch (e) { showError(e); }
  b.disabled = false;
}
async function downloadPicked() {
  const pk = state.picker, ids = [...pk.sel];
  const r = await Stashd.channelDownload(pk.id, ids, choice());
  const bits = [r.queued && `${r.queued} queued`, r.existing && `${r.existing} already there`, r.failed && `${r.failed} failed`].filter(Boolean);
  state.picker = null; renderPicker();
  confirmSent(r.queued ? `${r.queued} sent` : "Sent");
  note(bits.join(", ") + (r.error ? `. ${r.error.title}` : "") + ".", r.failed ? "warn" : "");
}

/* ---------- send all open tabs ---------- */
async function tabsStart() {
  note("");
  let ok = false;
  try { ok = await ext.permissions.request({ permissions: ["tabs"] }); } catch { /* treated as refused */ }   // first await: needs the click
  if (!ok) return note("Reading your tab list was not allowed, so Stashd can’t see the other tabs.", "warn");
  const seen = new Set(), list = [];
  for (const t of await ext.tabs.query({ currentWindow: true })) {
    if (Stashd.classify(t.url || "", state.allowAny).type !== "video") continue;
    const k = t.url.split("#")[0];
    if (!seen.has(k)) { seen.add(k); list.push({ url: k, title: t.title || k }); }
  }
  if (!list.length) return note("No video pages are open in this window.", "warn");
  state.bulk = list; renderBulk();
}
function renderBulk() {
  const b = state.bulk;
  $("#bulk").hidden = !b;
  if (b) {
    $("#bk-h").textContent = `Send ${b.length} ${b.length === 1 ? "tab" : "tabs"} as ${choiceLabel()}?`;
    const shown = b.slice(0, 5).map((x) => h("li", { text: x.title }));
    if (b.length > 5) shown.push(h("li", { class: "more", text: `and ${b.length - 5} more` }));
    $("#bk-list").replaceChildren(...shown);
  }
  paintPage();
}
async function bulkSend() {
  const urls = state.bulk.map((x) => x.url), go = $("#bk-go");
  go.disabled = true;
  try {
    const r = await Stashd.createBulk({ urls, ...choice() });
    const bits = [r.created && `${r.created} queued`, r.existing && `${r.existing} already there`, r.failed && `${r.failed} failed`].filter(Boolean);
    note(bits.join(", ") + (r.firstError ? `. ${r.firstError.title}: ${r.firstError.message}` : "") + ".", r.failed ? "warn" : "");
    state.bulk = null; renderBulk();
    ext.runtime.sendMessage({ type: "poll" }).catch(() => {});
    await loadJobs();
  } catch (e) { showError(e); }
  go.disabled = false;
}

/* ---------- queue rows, updated in place so the rail animates ---------- */
function makeRow(j) {
  const th = h("img", { class: "jth", alt: "" }), title = h("div", { class: "jtitle" });
  const code = h("span", { class: "code", text: "STD-" + j.id.slice(0, 4).toUpperCase() }), site = h("span"), chip = h("span", { class: "chip" }), pct = h("div", { class: "pct" });
  const acts = h("div", { class: "acts" });
  const rail = h("div", { class: "rail", "aria-hidden": "true" }, STAGES.map(() => h("i", {}, h("b"))));
  const now = h("span", { class: "now" }), more = h("span"), fail = h("div", { class: "note bad fail", role: "alert" });
  const el = h("li", { class: "job" },
    h("div", { class: "j1" }, th, h("div", { class: "jt" }, title, h("div", { class: "jsub" }, code, site, chip)), pct),
    rail, h("div", { class: "stat" }, now, more), fail, acts);

  const act = (label, icon, fn, cls = "") => {
    const b = h("button", { class: "btn sm " + cls, title: label }, ico(icon), h("span", { text: label }));
    b.onclick = async () => { b.disabled = true; try { await fn(); } catch (e) { showError(e); b.disabled = false; } };
    return b;
  };
  const gone = (j) => act("Remove", "x", () => Stashd.remove(j.id), "quiet");
  let actKey = "";
  function update(j) {
    const done = j.state === "done" || j.state === "expired", failed = j.state === "failed";
    const st = done ? 4 : (STAGE_IDX[j.stage] ?? STAGE_IDX[j.state] ?? 0);
    title.textContent = j.title || "Fetching details…";
    site.textContent = j.site_name; chip.textContent = qLabel(j);
    el.classList.toggle("failed", failed);
    [...rail.children].forEach((seg, i) => {
      seg.className = (i < st || done ? "done" : "") + (i === st && !done ? " cur" : "");
      seg.firstChild.style.transform = i === st && !done && !failed ? `scaleX(${i === 2 ? Math.max(.04, j.percent / 100) : .5})` : "";
    });
    pct.replaceChildren(); pct.hidden = j.state !== "downloading";
    if (j.state === "downloading") { pct.append(String(Math.round(j.percent)), h("small", { text: "%" })); }
    if (j.state === "done") { now.textContent = "Ready to save"; more.textContent = mb(j.size_bytes); }
    else if (j.state === "expired") { now.textContent = "File deleted"; more.textContent = "Retry to fetch it again"; }
    else if (failed) { now.textContent = "Stopped"; more.textContent = ""; }
    else if (j.state === "cancelled") { now.textContent = "Cancelled"; more.textContent = ""; }
    else if (j.state === "downloading") { now.textContent = "Downloading"; more.textContent = [j.speed_bps ? (j.speed_bps / 1e6).toFixed(1) + " MB/s" : "", eta(j.eta_s)].filter(Boolean).join("   "); }
    else { now.textContent = STAGES[st]; more.textContent = j.attempt > 1 ? `Attempt ${j.attempt}` : ""; }
    fail.hidden = !j.error; fail.replaceChildren();
    if (j.error) fail.append(ico("alert"), h("span", { text: `${j.error.title}. ${j.error.message}` }));
    const zip = !!(j.extras && j.extras.length), key = j.state + (zip ? "z" : "");
    if (key !== actKey) {
      actKey = key;
      const set = j.state === "done" ? [act(zip ? "Save ZIP" : "Save file", "tray", () => Stashd.saveFile(j.id, zip), "tonal"), gone(j)]
        : ["failed", "cancelled", "expired"].includes(j.state) ? [act("Retry", "retry", () => Stashd.retry(j.id), "tonal"), gone(j)]
        : [act("Cancel", "stop", () => Stashd.cancel(j.id), "quiet")];
      acts.replaceChildren(...set);
    }
    if (j.thumb && !thumbs.has(j.id)) { thumbs.set(j.id, null); Stashd.thumbUrl(j.id).then((u) => { thumbs.set(j.id, u); if (u) { th.src = u; th.hidden = false; } }).catch(() => {}); }
    th.hidden = !thumbs.get(j.id) && !j.thumb;
    if (thumbs.get(j.id)) th.src = thumbs.get(j.id);
  }
  update(j);
  return { el, update };
}

function renderQueue() {
  const list = [...byId.values()].sort((a, b) => b.created_at - a.created_at).slice(0, 6);
  const keep = new Set(list.map((j) => j.id));
  for (const [id, r] of rows) if (!keep.has(id)) { r.el.remove(); rows.delete(id); }
  const ul = $("#jobs");
  list.forEach((j, i) => {
    let r = rows.get(j.id);
    if (!r) { r = makeRow(j); rows.set(j.id, r); if (j.id === fresh && !calm) r.el.classList.add("enter"); } else r.update(j);
    if (ul.children[i] !== r.el) ul.insertBefore(r.el, ul.children[i] || null);
  });
  const active = list.filter(Stashd.isActive).length;
  $("#qcount").textContent = active ? `${active} in progress` : list.length ? "All finished" : "";
  $("#empty").hidden = list.length > 0;
}

async function loadJobs() {
  const list = await Stashd.listJobs();
  byId.clear(); list.forEach((j) => byId.set(j.id, j));
  if (state.errShown === "jobs") note("");   // only clear an error that loading the queue caused
  setConn(true); renderQueue();
}

/* Live updates: one event stream while the popup is open. If it drops, reload the list and reconnect. */
function onEvent(ev, d) {
  if (ev === "job") {
    byId.set(d.id, d); renderQueue();
    if (d.state === "done" || d.state === "failed") ext.runtime.sendMessage({ type: "poll" }).catch(() => {});
  } else if (ev === "removed") { byId.delete(d.id); renderQueue(); }
}
async function live() {
  for (;;) {
    try { await loadJobs(); } catch (e) { showError(e, "jobs"); await sleep(6000); continue; }
    try { await Stashd.stream(onEvent, undefined); } catch { /* fall through to a reload */ }
    await sleep(3000);
  }
}

/* ---------- boot ---------- */
async function refreshTab(first) {
  let tab;
  try { [tab] = await ext.tabs.query({ active: true, currentWindow: true }); } catch { return; }
  const old = state.tab;
  if (!first && old && tab && old.id === tab.id && old.url === tab.url && old.title === tab.title) return;
  if (!first && old && tab && tab.url === undefined && old.id !== tab.id) {
    // Without the "tabs" permission the browser hides the address of a tab you switch to while this popup is open.
    state.tab = tab; state.page = Stashd.classify("", state.allowAny); paintPage();
    note("Reopen this popup on this tab to send it.");
    return;
  }
  const moved = first || !old || !tab || old.id !== tab.id || old.url !== tab.url;
  state.tab = tab; state.page = Stashd.classify(tab?.url || "", state.allowAny);
  if (moved && !first) note("");
  paintPage();
}

async function init() {
  state.cfg = await Stashd.getCfg();
  $("#gear").onclick = $("#open-settings").onclick = () => ext.runtime.openOptionsPage();
  $("#open").onclick = Stashd.openServer;
  if (!state.cfg.server || !(await Stashd.hasAccess(state.cfg.server))) { $("#setup").hidden = false; $("#foot").hidden = true; return; }
  try { ext.runtime.connect({ name: "popup" }); } catch { /* notifications may repeat while the popup is open */ }
  $("#app").hidden = false;
  try { state.allowAny = !!(await Stashd.system()).allow_any_site; setConn(true); } catch (e) { showError(e); }
  await refreshTab(true);
  paintOptions();
  // Feeds like YouTube Shorts, TikTok and Reels change the address without reloading the page,
  // and the popup stays open while you scroll. Follow the active tab so the link never goes stale.
  const follow = () => refreshTab(false);
  try { ext.tabs.onUpdated.addListener(follow); ext.tabs.onActivated.addListener(follow); } catch { /* polling below still covers it */ }
  setInterval(follow, 1000);
  $("#kind").onclick = async (e) => { const v = e.target.closest("button")?.dataset.v; if (!v) return; state.cfg.kind = v; await Stashd.setCfg({ kind: v }); paintOptions(); if (state.bulk) renderBulk(); };
  $("#qual").onclick = async (e) => {
    const v = e.target.dataset?.v; if (!v) return;
    const key = state.cfg.kind === "audio" ? "aq" : "vq"; state.cfg[key] = v; await Stashd.setCfg({ [key]: v }); paintOptions(); if (state.bulk) renderBulk();
  };
  $("#extras").onclick = async (e) => {
    const v = e.target.closest("button")?.dataset.v; if (!v) return;
    const set = new Set(state.cfg.extras); set.has(v) ? set.delete(v) : set.add(v);
    state.cfg.extras = [...set]; await Stashd.setCfg({ extras: state.cfg.extras }); paintOptions();
  };
  $("#go").onclick = send;
  $("#tabs-btn").onclick = tabsStart;
  $("#bk-go").onclick = bulkSend;
  $("#bk-no").onclick = () => { state.bulk = null; renderBulk(); };
  $("#pk-more").onclick = pickMore;
  $("#pk-new").onclick = () => { const pk = state.picker; pk.sel = new Set(pk.videos.slice(0, pk.shown).filter(pickable).map((v) => v.id)); renderPicker(); };
  $("#pk-none").onclick = () => { state.picker.sel.clear(); renderPicker(); };
  document.addEventListener("keydown", (e) => { if (e.key === "Enter" && !(e.target instanceof HTMLButtonElement) && !(e.target instanceof HTMLInputElement)) send(); });
  live();
}
init();