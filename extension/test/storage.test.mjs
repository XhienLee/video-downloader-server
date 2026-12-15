// Password storage: node test/storage.test.mjs   (no browser needed; loads src/api.js against a fake storage)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

function fresh(withSession = true) {
  const mk = () => { const d = {}; return { d, async get(k) { const keys = Array.isArray(k) ? k : [k]; return Object.fromEntries(keys.filter((x) => x in d).map((x) => [x, d[x]])); },
    async set(o) { Object.assign(d, o); }, async remove(k) { for (const x of [].concat(k)) delete d[x]; } }; };
  const local = mk(), session = mk();
  const chrome = { storage: withSession ? { local, session } : { local } };
  const ctx = { chrome, TextEncoder, URL, console };
  ctx.globalThis = ctx;
  vm.runInNewContext(readFileSync(new URL("../src/api.js", import.meta.url), "utf8"), ctx);
  return { S: ctx.Stashd, local, session };
}

// default: nothing on disk, password only in session storage
let { S, local, session } = fresh();
assert.equal((await S.getCfg()).rememberPw, false);
await S.setCfg({ password: "pw1" });
assert.equal("password" in local.d, false, "password must not reach disk by default");
assert.equal(session.d.password, "pw1");
assert.equal((await S.getCfg()).password, "pw1");

// turning remember on moves it to disk, turning it off moves it back
await S.setCfg({ rememberPw: true });
assert.equal(local.d.password, "pw1"); assert.equal("password" in session.d, false);
assert.equal((await S.getCfg()).rememberPw, true);
await S.setCfg({ password: "pw2" });
assert.equal(local.d.password, "pw2");
await S.setCfg({ rememberPw: false });
assert.equal("password" in local.d, false); assert.equal(session.d.password, "pw2");

// after a browser restart the session is gone: the password is gone, the other settings stay
session.d = {}; session.get = async () => ({});
const after = await S.getCfg();
assert.equal(after.password, "");

// someone who saved a password before it was optional keeps it remembered
({ S, local, session } = fresh());
local.d.password = "old"; local.d.server = "http://127.0.0.1:8000";
let c = await S.getCfg();
assert.equal(c.password, "old"); assert.equal(c.rememberPw, true);
await S.setCfg({ notify: true });   // an unrelated change must not move the password
assert.equal(local.d.password, "old");

// a browser without session storage still works (password stays on disk, nothing is lost)
({ S, local } = fresh(false));
await S.setCfg({ password: "pw3" });
assert.equal((await S.getCfg()).password, "pw3");
console.log("storage tests passed");
