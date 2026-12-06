#!/usr/bin/env python3
"""Builds the browser packages from src/, themes/ and manifests/.

  python build.py                          Chrome + Firefox, classic design -> dist/
  python build.py --design consignment     the freight-paperwork design instead
  python build.py --target firefox --firefox-id stashd@example.com --version 0.3.2
  python build.py --check                  only validate manifests and referenced files

Prefer a window? Run  python builder.py  (opens the builder in your browser).
"""
import argparse, json, re, shutil, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).parent
SRC, THEMES, OUT = ROOT / "src", ROOT / "themes", ROOT / "dist"
TARGETS = ("chrome", "firefox")
DEFAULT_THEME = "classic"
THEME_INFO = {
    "classic": "Classic: soft teal, rounded white cards, perforated ticket",
    "consignment": "Consignment: container blue and safety yellow, square freight paperwork",
}
VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}$")
GECKO_RE = re.compile(r"^([A-Za-z0-9._-]+@[A-Za-z0-9.-]+|\{[0-9a-fA-F-]{36}\})$")
KEY_RE = re.compile(r"^((Ctrl|Alt|Command|MacCtrl)\+)(Shift\+)?([A-Z0-9]|F[1-9][0-2]?|Comma|Period|Home|End|PageUp|PageDown|Space|Insert|Delete|Up|Down|Left|Right)$")


def refs(m):
    out = set(m.get("icons", {}).values()) | set(m["action"].get("default_icon", {}).values())
    out |= {m["action"]["default_popup"], m["options_ui"]["page"]}
    bg = m["background"]
    out |= set(bg.get("scripts", [])) | ({bg["service_worker"]} if "service_worker" in bg else set())
    return out


def themes():
    return sorted(p.name for p in THEMES.iterdir() if p.is_dir())


def load(name):
    return json.loads((ROOT / "manifests" / f"{name}.json").read_text(encoding="utf-8"))


def check(name, theme=DEFAULT_THEME):
    m = load(name)
    have = {p.relative_to(d).as_posix() for d in (SRC, THEMES / theme) for p in d.rglob("*") if p.is_file()}
    missing = sorted(f for f in refs(m) if f not in have)
    if missing:
        raise SystemExit(f"{name}: missing files {missing}")
    return m


def build(targets=TARGETS, theme=DEFAULT_THEME, version=None, firefox_id=None, shortcut=None, out=OUT):
    """Returns a list of {target, zip, path, kb, notes}. Raises ValueError on bad input."""
    targets = [t for t in TARGETS if t in targets]
    if not targets:
        raise ValueError("Pick at least one browser.")
    if theme not in themes():
        raise ValueError(f"Unknown design '{theme}'.")
    if version and not VERSION_RE.match(version):
        raise ValueError("Version must look like 1.2.3 (up to four numbers).")
    if firefox_id and not GECKO_RE.match(firefox_id):
        raise ValueError("Firefox add-on ID must look like name@domain.example or {uuid}.")
    if shortcut and not KEY_RE.match(shortcut):
        raise ValueError("Shortcut must look like Alt+Shift+S (needs Ctrl, Alt or Command).")
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    results = []
    for t in targets:
        m = check(t, theme)
        notes = []
        if version:
            m["version"] = version
        if shortcut:
            m["commands"]["_execute_action"]["suggested_key"]["default"] = shortcut
        if t == "firefox":
            if firefox_id:
                m["browser_specific_settings"]["gecko"]["id"] = firefox_id
        d = out / t
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(SRC, d)
        shutil.copytree(THEMES / theme, d, dirs_exist_ok=True)
        (d / "manifest.json").write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        z = out / f"stashd-sender-{t}-{m['version']}.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(d.rglob("*")):
                if p.is_file():
                    zf.write(p, p.relative_to(d).as_posix())
        results.append({"target": t, "zip": z.name, "path": str(z), "folder": str(d), "kb": z.stat().st_size // 1024, "version": m["version"], "notes": notes})
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", choices=("all",) + TARGETS, default="all")
    ap.add_argument("--design", choices=themes(), default=DEFAULT_THEME)
    ap.add_argument("--version"); ap.add_argument("--firefox-id"); ap.add_argument("--shortcut")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    tg = TARGETS if a.target == "all" else (a.target,)
    if a.check:
        for t in tg: check(t, a.design)
        print("manifests ok"); sys.exit()
    try:
        for r in build(tg, a.design, a.version, a.firefox_id, a.shortcut):
            print(f"{r['target']}: {r['zip']} ({r['kb']} KB)")
            for n in r["notes"]: print("  note:", n)
    except ValueError as e:
        sys.exit(f"error: {e}")