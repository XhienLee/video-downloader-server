"use strict";
const ext = globalThis.browser || globalThis.chrome;
const $ = (s) => document.querySelector(s);
const STAGES = ["Queued", "Extracting", "Downloading", "Processing", "Done"];
const STAGE_IDX = { queued: 0, extracting: 1, downloading: 2, processing: 3 };
const QUALS = { video: [["1080p", "1080p"], ["720p", "720p"], ["480p", "480p"]], audio: [["mp3", "MP3"], ["m4a", "M4A"]] };
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const state = { cfg: null, tab: null, page: null, busy: false, allowAny: false };
const rows = new Map(), thumbs = new Map();
let timer = 0, fresh = null, resetTimer = 0;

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

/* ---------- messages ---------- */
function note(text, kind = "", action) {
  const m = $("#msg");
  m.replaceChildren();
  if (!text) return;
  const n = h("div", { class: "note " + kind }, ico(kind === "bad" ? "alert" : kind === "warn" ? "alert" : "check"), h("span", { text }));
  if (action) { const b = h("button", { class: "btn sm quiet", text: action.label }); b.onclick = action.run; n.append(b); }
  m.append(n);
}
function showError(e) {
  const fix = ["auth", "no_access", "not_configured"].includes(e.code);
  note(`${e.title || "Something went wrong"}. ${e.message || ""}`, "bad", fix ? { label: "Settings", run: () => ext.runtime.openOptionsPage() } : null);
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
}
function paintPage() {
  const t = state.tab, p = state.page, ok = p.type === "video" || p.type === "channel";
  $("#ptitle").textContent = t?.title || t?.url || "No page open";
  $("#phost").textContent = p.host || "";
  $("#ticket").classList.toggle("no", !ok);
  $("#stub-t").textContent = p.type === "channel" ? "Channel" : p.type === "video" ? p.name : "Not supported";
  $("#stub-i").firstElementChild.setAttribute("href", `icons.svg#${ok ? "check" : "alert"}`);
  const fav = $("#fav");
  if (t?.favIconUrl) { fav.src = t.favIconUrl; fav.hidden = false; fav.onerror = () => (fav.hidden = true); }
  $("#opts").hidden = !ok || p.type === "channel";
  const go = $("#go");
  go.disabled = !ok || state.busy;
  if (!go.classList.contains("done")) {
    go.querySelector("use")?.setAttribute("href", state.busy ? "icons.svg#spin" : "icons.svg#tray");
    go.querySelector("svg").classList.toggle("spin", state.busy);
    $("#golbl").textContent = state.busy ? "Sending" : p.type === "channel" ? "Add channel" : "Send to Stashd";
  }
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
  const { page, tab, cfg } = state;
  state.busy = true; paintPage(); note("");
  try {
    if (page.type === "channel") {
      await Stashd.addChannel(tab.url);
      confirmSent("Channel added");
      note("Open Stashd to choose which videos to download.", "", { label: "Open", run: Stashd.openServer });
    } else {
      const kind = cfg.kind, quality = kind === "audio" ? cfg.aq : cfg.vq;
      const { job, created } = await Stashd.createJob({ url: tab.url, kind, quality });
      if (created) { fresh = job.id; confirmSent("Sent"); } else note("Already in the queue with these options.", "warn");
    }
    ext.runtime.sendMessage({ type: "poll" }).catch(() => {});
    setConn(true);
    await refresh();
  } catch (e) { showError(e); }
  state.busy = false; paintPage();
}

/* ---------- queue rows, updated in place so the rail animates ---------- */
function makeRow(j) {
  const th = h("img", { class: "jth", alt: "" }), title = h("div", { class: "jtitle" });
  const site = h("span"), chip = h("span", { class: "chip" }), pct = h("div", { class: "pct" });
  const acts = h("div", { class: "acts" });
  const rail = h("div", { class: "rail", "aria-hidden": "true" }, STAGES.map(() => h("i", {}, h("b"))));
  const now = h("span", { class: "now" }), more = h("span"), fail = h("div", { class: "note bad fail", role: "alert" });
  const el = h("li", { class: "job" },
    h("div", { class: "j1" }, th, h("div", { class: "jt" }, title, h("div", { class: "jsub" }, site, chip)), pct),
    rail, h("div", { class: "stat" }, now, more), fail, acts);

  const act = (label, icon, fn, cls = "") => {
    const b = h("button", { class: "btn sm " + cls, title: label }, ico(icon), h("span", { text: label }));
    b.onclick = async () => { b.disabled = true; try { await fn(); await refresh(); } catch (e) { showError(e); b.disabled = false; } };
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
    if (j.state !== actKey) {
      actKey = j.state;
      const set = j.state === "done" ? [act("Save file", "tray", () => Stashd.saveFile(j.id), "tonal"), gone(j)]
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

async function refresh() {
  clearTimeout(timer);
  let list = [];
  try { list = (await Stashd.listJobs()).sort((a, b) => b.created_at - a.created_at).slice(0, 6); setConn(true); }
  catch (e) { showError(e); timer = setTimeout(refresh, 8000); return; }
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
  timer = setTimeout(refresh, active ? 1500 : 8000);
}

/* ---------- boot ---------- */
async function init() {
  state.cfg = await Stashd.getCfg();
  $("#gear").onclick = $("#open-settings").onclick = () => ext.runtime.openOptionsPage();
  $("#open").onclick = Stashd.openServer;
  if (!state.cfg.server || !(await Stashd.hasAccess(state.cfg.server))) { $("#setup").hidden = false; $("#foot").hidden = true; return; }
  $("#app").hidden = false;
  try { state.allowAny = !!(await Stashd.system()).allow_any_site; setConn(true); } catch (e) { showError(e); }
  const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
  state.tab = tab; state.page = Stashd.classify(tab?.url || "", state.allowAny);
  paintOptions(); paintPage();
  $("#kind").onclick = async (e) => { const v = e.target.closest("button")?.dataset.v; if (!v) return; state.cfg.kind = v; await Stashd.setCfg({ kind: v }); paintOptions(); };
  $("#qual").onclick = async (e) => {
    const v = e.target.dataset?.v; if (!v) return;
    const key = state.cfg.kind === "audio" ? "aq" : "vq"; state.cfg[key] = v; await Stashd.setCfg({ [key]: v }); paintOptions();
  };
  $("#go").onclick = send;
  document.addEventListener("keydown", (e) => { if (e.key === "Enter" && !(e.target instanceof HTMLButtonElement)) send(); });
  refresh();
}
init();
