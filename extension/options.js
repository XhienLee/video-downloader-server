"use strict";
const ext = globalThis.browser || globalThis.chrome;
const $ = (s) => document.querySelector(s);
const svg = (name, cls = "") => `<svg class="i ${cls}" aria-hidden="true"><use href="icons.svg#${name}"/></svg>`;

function fieldError(id, text) {
  const e = $(`#${id}-e`), inp = $(id === "pw" ? "#password" : "#server");
  e.hidden = !text; e.innerHTML = ""; inp.setAttribute("aria-invalid", String(!!text));
  if (text) { e.insertAdjacentHTML("afterbegin", svg("alert")); e.append(document.createTextNode(text)); }
}
function step(list, kind, title, detail) {
  const icon = { ok: "check", bad: "x", neutral: "dash", wait: "spin" }[kind];
  const li = document.createElement("li"); li.className = kind;
  li.innerHTML = svg(icon, kind === "wait" ? "spin" : "");
  const d = document.createElement("div");
  const b = document.createElement("b"); b.textContent = title; d.append(b);
  if (detail) { const s = document.createElement("span"); s.textContent = detail; d.append(s); }
  li.append(d); list.append(li);
}
function paintDefaults(c) {
  for (const id of ["kind", "vq", "aq"]) document.querySelectorAll(`#${id} button`).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === c[id])));
}
async function load() {
  const c = await Stashd.getCfg();
  $("#server").value = c.server; $("#password").value = c.password; paintDefaults(c);
}

$("#peek").onclick = () => {
  const p = $("#password"), show = p.type === "password";
  p.type = show ? "text" : "password";
  $("#peek").setAttribute("aria-pressed", String(show)); $("#peek").setAttribute("aria-label", show ? "Hide password" : "Show password");
  $("#peek").firstElementChild.firstElementChild.setAttribute("href", `icons.svg#${show ? "eye-off" : "eye"}`);
};

$("#form").onsubmit = async (ev) => {
  ev.preventDefault();
  const steps = $("#steps"), warn = $("#warn"), btn = $("#save");
  fieldError("server", ""); fieldError("pw", ""); steps.replaceChildren(); warn.replaceChildren(); steps.hidden = false;
  let server;
  try { server = Stashd.normalizeServer($("#server").value); } catch (e) { steps.hidden = true; return fieldError("server", `${e.title}. ${e.message}`); }
  const host = new URL(server).host;
  btn.disabled = true;
  // The permission prompt needs a user gesture, so it is the first await in this handler.
  let granted = false;
  try { granted = await ext.permissions.request({ origins: [Stashd.originPattern(server)] }); } catch { /* treated as refused */ }
  if (!granted) {
    step(steps, "bad", "Access to this server was not allowed", "The extension can only talk to an address you approve.");
    fieldError("server", "Allow access when your browser asks, then try again."); btn.disabled = false; return;
  }
  step(steps, "ok", `Allowed to talk to ${host}`);
  const password = $("#password").value;
  await Stashd.setCfg({ server, password }); $("#server").value = server;
  try {
    const sys = await Stashd.system();
    step(steps, "ok", "Stashd answered", `${sys.engine.name} ${sys.engine.version || ""}, ${sys.workers.busy} of ${sys.workers.total} workers busy`.replace(/\s+,/, ","));
    if (password) step(steps, "ok", "Password accepted");
    else step(steps, "neutral", "This server has no password", "Anyone who can reach it can queue downloads.");
    step(steps, "ok", sys.allow_any_site ? "Accepts links from any public site" : "Accepts YouTube, TikTok, Instagram and Facebook");
    if (password && server.startsWith("http:") && !Stashd.isLocalish(server))
      warn.innerHTML = `<div class="note warn">${svg("alert")}<span>This address uses plain HTTP, so the password travels unencrypted. Use HTTPS or a VPN.</span></div>`;
  } catch (e) {
    if (e.code === "auth") {
      step(steps, "ok", "Stashd answered");
      const m = password ? "The server rejected this password." : "This server asks for a password."; step(steps, "bad", e.title, m); fieldError("pw", m);
    } else { step(steps, "bad", e.title, e.message); fieldError("server", e.message); }
  }
  btn.disabled = false;
};

$("#forget").onclick = async () => {
  const c = await Stashd.getCfg();
  if (c.server) { try { await ext.permissions.remove({ origins: [Stashd.originPattern(c.server)] }); } catch { /* already gone */ } }
  await ext.storage.local.remove(["server", "password"]);
  $("#server").value = ""; $("#password").value = ""; fieldError("server", ""); fieldError("pw", "");
  $("#steps").replaceChildren(); $("#steps").hidden = false;
  step($("#steps"), "neutral", "Server and password removed from this browser");
};

document.addEventListener("click", async (e) => {
  const b = e.target.closest(".seg button"); if (!b) return;
  await Stashd.setCfg({ [b.parentElement.id]: b.dataset.v }); paintDefaults(await Stashd.getCfg());
});
load();
