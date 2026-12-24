#!/usr/bin/env python3
"""Build the zero-backend, self-contained Web Audio Magic Trackpad simulator.

Deterministic, stdlib-only Python 3.11+ generator that:
  1. Reads the three allow-listed public-domain/original preset JSONs plus
     presets/default_glass_profile.json (never bundles silver-bells.json).
  2. Writes docs/demo.html (standalone GitHub Pages-ready interactive demo).
  3. Injects the exact same self-contained widget into docs/nicklosier-blog.html
     between <!-- BEGIN INTERACTIVE DEMO --> and <!-- END INTERACTIVE DEMO -->
     markers (idempotent on re-runs), and keeps the opening date line synced.

Usage:
  python3 tools/build_web_demo.py
  python3 tools/build_web_demo.py --check
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PRESETS_DIR = REPO_ROOT / "presets"
DOCS_DIR = REPO_ROOT / "docs"
DEMO_HTML = DOCS_DIR / "demo.html"
BLOG_HTML = DOCS_DIR / "nicklosier-blog.html"

BEGIN_MARKER = "<!-- BEGIN INTERACTIVE DEMO -->"
END_MARKER = "<!-- END INTERACTIVE DEMO -->"

CLONE_CMD = (
    "git clone https://github.com/n0012/trackpad-drum-solo.git && "
    "cd trackpad-drum-solo && ./build.sh && "
    "./trackpad-drum-solo demo --external --require-muted"
)

# Explicit allow-list keeps silver-bells.json out of the embedded public bundle.
EMBEDDED_PRESETS: tuple[tuple[str, str], ...] = (
    ("carol-of-the-bells", "Carol of the Bells"),
    ("jingle-bells", "Jingle Bells"),
    ("blue-man-glass", "PVC on Glass"),
)

# Must match tools/render_wav.py VOICE_IDS and RUDIMENT_TAPS order exactly.
VOICE_IDS: tuple[str, ...] = (
    "kick", "sub_kick", "snare", "rimshot", "hat_closed", "hat_open",
    "crash", "clap", "tom_high", "tom_mid", "tom_floor", "cowbell",
    "pvc_1", "pvc_2", "pvc_3", "pvc_4", "pvc_5", "pvc_6", "bell",
)
VOICE_INDEX = {v: i for i, v in enumerate(VOICE_IDS)}
RUDIMENT_IDS: tuple[str, ...] = ("single", "flam", "drag", "double", "buzz")
RUDIMENT_INDEX = {r: i for i, r in enumerate(RUDIMENT_IDS)}

# Rotating bell motifs when the user clicks ★ BELL or presses B.
BELL_MOTIFS: dict[str, list[float]] = {
    "carol-of-the-bells": [466.16, 440, 466.16, 392, 587.33, 523.25, 587.33, 466.16, 783.99],
    "jingle-bells": [659.25, 659.25, 659.25, 659.25, 659.25, 659.25, 659.25, 783.99, 523.25, 587.33, 659.25],
    "blue-man-glass": [587.33, 698.46, 783.99, 880, 1046.5, 1174.66],
}
BELL_SCALES: dict[str, list[float]] = {
    "carol-of-the-bells": [392, 440, 466.16, 523.25, 587.33, 622.25, 698.46, 783.99],
    "jingle-bells": [523.25, 587.33, 659.25, 698.46, 783.99, 880, 987.77, 1046.5],
    "blue-man-glass": [587.33, 698.46, 783.99, 880, 1046.5, 1174.66, 1396.91, 1567.98],
}


def _num(val: float) -> int | float:
    f = float(val)
    return int(f) if f.is_integer() else round(f, 3)


def _pack_hit(hit: dict[str, Any]) -> list[Any]:
    voice = str(hit["voice"])
    if voice not in VOICE_INDEX:
        raise ValueError(f"Unknown voice: {voice!r}")
    rud = str(hit.get("rudiment", "single"))
    if rud not in RUDIMENT_INDEX:
        raise ValueError(f"Unknown rudiment: {rud!r}")
    row: list[Any] = [
        _num(hit["step"]),
        VOICE_INDEX[voice],
        _num(hit["vel"]),
        _num(hit["hz"]) if hit.get("hz") is not None else 0,
        _num(hit["dur_ms"]) if hit.get("dur_ms") is not None else 0,
        RUDIMENT_INDEX[rud],
    ]
    while len(row) > 3 and row[-1] == 0:
        row.pop()
    return row


def _pack_preset(slug: str, label: str) -> dict[str, Any]:
    score = json.loads((PRESETS_DIR / f"{slug}.json").read_text(encoding="utf-8"))
    t = score["timing"]
    sf = score.get("safety", {})
    pvc = score.get("pvc_tuning", {})
    pat_names = sorted(score["patterns"].keys())
    pat_idx = {k: i for i, k in enumerate(pat_names)}
    pats = [[_pack_hit(h) for h in score["patterns"][k]["hits"]] for k in pat_names]
    arr = [
        [int(e["bar"]), pat_idx[e["pattern"]]]
        + ([int(e["energy_override"])] if e.get("energy_override") is not None else [])
        for e in score["arrangement"]
    ]
    return {
        "slug": slug,
        "label": label,
        "title": str(score.get("meta", {}).get("title", label)),
        "t": [_num(t["bpm"]), _num(t.get("swing", 0.0)), int(t.get("count_in_bars", 0)), int(t["total_bars"])],
        "s": [_num(sf.get("max_amp", 0.75)), _num(sf.get("max_rolling_duty_5s", 0.55))],
        "pvc": [str(pvc.get("scale_name", "")), [_num(x) for x in pvc.get("tubes_hz", [])]],
        "sec": [[int(s["bar_start"]), int(s["bar_end"]), str(s["label"]), int(s["energy"])] for s in score["structure"]],
        "pat": pats,
        "arr": arr,
        "bm": BELL_MOTIFS[slug],
        "bs": BELL_SCALES[slug],
    }


def _load_bundle() -> dict[str, Any]:
    gp = json.loads((PRESETS_DIR / "default_glass_profile.json").read_text(encoding="utf-8"))
    return {
        "v": list(VOICE_IDS),
        "r": list(RUDIMENT_IDS),
        "g": {
            "p": [_num(x) for x in gp.get("peaks_hz", [])],
            "d": [_num(x) for x in gp.get("dead_spots_hz", [])],
            "r": [_num(x) for x in gp.get("recommended_pvc_hz", [])],
        },
        "tr": [_pack_preset(slug, label) for slug, label in EMBEDDED_PRESETS],
    }


def _js_json(obj: Any) -> str:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=True, sort_keys=True)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _min_css(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    css = re.sub(r"\s+", " ", css)
    css = re.sub(r"\s*([{}:;,>+~])\s*", r"\1", css)
    return css.replace(";}", "}").strip()


def _min_html(markup: str) -> str:
    lines = [ln.strip() for ln in markup.splitlines() if ln.strip()]
    return "\n".join(lines)


def _min_js(js: str) -> str:
    """Safe lexer-based whitespace and comment stripper (no renaming)."""
    out: list[str] = []
    n = len(js)
    i = 0
    prev_sig = ""
    pending_space = False
    pending_nl = False
    ident_ch = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")
    regex_prev = set("=(,[!&|?:;{}\n")

    def need_sep(a: str, b: str) -> bool:
        if not a or not b:
            return False
        if a in ident_ch and b in ident_ch:
            return True
        if (a == "+" and b == "+") or (a == "-" and b == "-"):
            return True
        if a == "/" and b == "/":
            return True
        return False

    while i < n:
        ch = js[i]
        nxt = js[i + 1] if i + 1 < n else ""
        if ch in ("'", '"', "`"):
            if pending_nl:
                out.append("\n")
            elif pending_space and need_sep(prev_sig, ch):
                out.append(" ")
            pending_space = pending_nl = False
            quote = ch
            buf = [ch]
            i += 1
            while i < n:
                c = js[i]
                buf.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    buf.append(js[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
            out.append("".join(buf))
            prev_sig = quote
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and js[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            end = js.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        if ch == "/" and prev_sig in regex_prev:
            if pending_nl:
                out.append("\n")
            elif pending_space and need_sep(prev_sig, ch):
                out.append(" ")
            pending_space = pending_nl = False
            buf = ["/"]
            i += 1
            in_cls = False
            while i < n:
                c = js[i]
                buf.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    buf.append(js[i])
                elif c == "[":
                    in_cls = True
                elif c == "]":
                    in_cls = False
                elif c == "/" and not in_cls:
                    i += 1
                    break
                i += 1
            while i < n and js[i].isalpha():
                buf.append(js[i])
                i += 1
            out.append("".join(buf))
            prev_sig = "/"
            continue
        if ch in " \t\r\n":
            if ch == "\n":
                pending_nl = True
            else:
                pending_space = True
            i += 1
            continue
        if pending_nl:
            if prev_sig in ("", "{", "}", ";", ",", "(", "[", "?", ":", "=", "+", "-", "*", "&", "|") or ch in ("}", ")", "]", ";", ",", ".", "?"):
                if need_sep(prev_sig, ch):
                    out.append(" ")
            else:
                out.append("\n")
        elif pending_space and need_sep(prev_sig, ch):
            out.append(" ")
        pending_space = pending_nl = False
        out.append(ch)
        prev_sig = ch
        i += 1
    return "".join(out)


WIDGET_CSS = """
.tds-w{
  --p:#fbfaf7;--s:#f3f0e8;--i:#141413;--is:#3d3a34;--if:#5f5a50;--l:#dad6c9;
  --c:#b8502e;--ch:#c25a38;--g:#2f7a4d;--a:#b87616;
  --fn:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;
  --fm:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  margin:1.75rem 0 2rem;font-family:var(--fn);color:var(--i);line-height:1.45;text-align:left;
}
.tds-w *,.tds-w *::before,.tds-w *::after{box-sizing:border-box}
.tds-w button{appearance:none;cursor:pointer;font-family:var(--fn)}
.tds-note{margin:0 0 .9rem;font-size:.98rem;color:var(--is);line-height:1.65}
.tds-sim{
  background:var(--p);border:1px solid var(--l);border-radius:18px;padding:1.1rem 1.15rem;
  box-shadow:0 1px 2px rgba(20,20,19,.04),0 14px 30px -22px rgba(20,20,19,.18);
  transition:border-color .15s;
}
.tds-sim.is-drag{border-color:var(--c);box-shadow:0 0 0 2px rgba(184,80,46,.16)}
.tds-top,.tds-tracks,.tds-ctrls,.tds-cg,.tds-m{display:flex;align-items:center}
.tds-top,.tds-ctrls{flex-wrap:wrap;justify-content:space-between;gap:.45rem .8rem}
.tds-top{margin-bottom:.8rem}
.tds-badge{
  display:inline-flex;align-items:center;gap:.45rem;font:400 .69rem var(--fm);
  letter-spacing:.03em;color:var(--if);background:var(--s);border:1px solid var(--l);
  border-radius:999px;padding:.25rem .68rem;
}
.tds-dot{width:7px;height:7px;border-radius:50%;background:#b4aea0;flex:0 0 auto;transition:.15s}
.tds-sim.is-play .tds-dot{background:var(--ch);box-shadow:0 0 0 3px rgba(194,90,56,.22)}
.tds-ios{display:none;font:400 .67rem var(--fm);color:var(--if)}
.tds-tracks{flex-wrap:wrap;gap:.38rem;margin-bottom:.9rem}
.tds-pill{
  font-size:.83rem;font-weight:500;color:var(--is);background:none;border:1px solid var(--l);
  border-radius:999px;padding:.35rem .8rem;white-space:nowrap;transition:.14s;
}
.tds-pill:hover{border-color:#b8b2a4;color:var(--i);background:var(--s)}
.tds-pill.on{background:var(--i);border-color:var(--i);color:#f7f6f1}
.tds-pill.on:hover{background:#272624}
.tds-load{margin-left:auto;border-style:dashed;font-family:var(--fm)!important;font-size:.73rem;padding:.35rem .7rem;color:var(--if)}
.tds-load:hover{border-color:var(--c);color:var(--c)}
.tds-cust{display:none}
.tds-cust.has{display:inline-flex;max-width:12rem;overflow:hidden;text-overflow:ellipsis}
.tds-err{display:none;margin:0 0 .7rem;padding:.45rem .7rem;border-radius:9px;background:#f8e6e0;border:1px solid #dfb4a6;color:#7e2f16;font-size:.8rem}
.tds-err.on{display:block}
.tds-tr{display:flex;align-items:center;gap:.75rem;margin-bottom:.9rem}
.tds-play{
  display:inline-flex;align-items:center;justify-content:center;gap:.4rem;min-width:90px;height:40px;
  padding:0 1rem;border-radius:999px;border:0;background:var(--c);color:#fff;
  font-size:.88rem;font-weight:600;flex:0 0 auto;transition:background .14s,transform .08s;
}
.tds-play:hover{background:#a24425}
.tds-play:active{transform:scale(.97)}
.tds-sim.is-play .tds-play{background:var(--i)}
.tds-sim.is-play .tds-play:hover{background:#2b2a27}
.tds-play svg{width:13px;height:13px;fill:currentColor;display:block}
.tds-pc{flex:1 1 auto;min-width:0}
.tds-m{justify-content:space-between;align-items:baseline;gap:.5rem;margin-bottom:.3rem}
.tds-sec{font-size:.82rem;font-weight:500;color:var(--i);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tds-tm{font:400 .73rem var(--fm);font-variant-numeric:tabular-nums;color:var(--if);flex:0 0 auto}
.tds-bh{padding:5px 0;cursor:pointer;touch-action:none}
.tds-bar{position:relative;height:7px;background:#e6e2d6;border-radius:999px;overflow:hidden}
.tds-bf{position:absolute;inset:0 auto 0 0;width:0;background:var(--ch);border-radius:999px;pointer-events:none}
.tds-bt{position:absolute;inset:0;pointer-events:none}
.tds-bt i{position:absolute;top:0;bottom:0;width:1px;background:rgba(251,250,247,.85)}
.tds-ci{
  font-family:var(--fm)!important;font-size:.69rem;color:var(--if);background:none;
  border:1px solid var(--l);border-radius:8px;padding:.34rem .55rem;flex:0 0 auto;white-space:nowrap;
}
.tds-ci:hover{border-color:#b8b2a4;color:var(--i)}
.tds-ci[aria-pressed="true"]{background:#f2e4dd;border-color:#d8a997;color:#8f391d}
.tds-st{padding:.85rem 1rem;border-radius:16px;border:1px solid #ddd8ca;margin-bottom:.9rem;transition:.25s}
.tds-st[data-s="wood"]{
  background:repeating-linear-gradient(180deg,rgba(122,88,52,.045) 0 2px,transparent 2px 9px),linear-gradient(180deg,#e9dcc7,#e0cfb4);
  border-color:#d2c0a3;
}
.tds-st[data-s="towel"]{
  background:repeating-linear-gradient(45deg,rgba(61,58,52,.038) 0 2px,transparent 2px 6px),repeating-linear-gradient(-45deg,rgba(61,58,52,.032) 0 2px,transparent 2px 6px),linear-gradient(180deg,#e3ded4,#d8d2c6);
  border-color:#c9c3b6;box-shadow:inset 0 2px 8px rgba(20,20,19,.06);
}
.tds-st[data-s="air"]{background:linear-gradient(180deg,#f5f3ec,#ece9e0);border:1px dashed #dcd8cc}
.tds-pad{
  position:relative;width:100%;height:118px;border-radius:14px;border:1px solid #cfcabd;
  background:linear-gradient(168deg,#fff,#f7f5ef 52%,#edeae0);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.95),inset 0 -2px 4px rgba(20,20,19,.04),0 6px 14px -8px rgba(20,20,19,.28),0 1px 2px rgba(20,20,19,.12);
  overflow:hidden;cursor:pointer;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;
  display:flex;align-items:center;justify-content:center;transition:transform .08s,box-shadow .18s,background .12s;
}
.tds-st[data-s="towel"] .tds-pad{box-shadow:inset 0 1px 0 rgba(255,255,255,.85),0 2px 4px rgba(20,20,19,.12)}
.tds-st[data-s="air"] .tds-pad{transform:translateY(-3px);box-shadow:inset 0 1px 0 rgba(255,255,255,.95),0 18px 28px -14px rgba(20,20,19,.3),0 2px 5px rgba(20,20,19,.08)}
.tds-pad.dm{transform:translateY(1px) scale(.996)!important;background:linear-gradient(168deg,#efece4,#e5e1d6);box-shadow:inset 0 2px 6px rgba(20,20,19,.09),0 1px 2px rgba(20,20,19,.12)!important}
.tds-z{position:absolute;left:.7rem;font:400 .6rem var(--fm);letter-spacing:.1em;text-transform:uppercase;color:var(--if);opacity:.5;pointer-events:none;transition:opacity .14s}
.tds-zt{top:.45rem}.tds-zb{bottom:.45rem}
.tds-zm{position:absolute;left:1rem;right:1rem;top:50%;border-top:1px dotted rgba(95,90,80,.2);pointer-events:none}
.tds-ph{position:relative;z-index:2;font-size:.82rem;color:var(--if);background:rgba(255,255,255,.64);padding:.22rem .66rem;border-radius:999px;border:1px solid rgba(207,202,189,.55);pointer-events:none;transition:opacity .14s}
.tds-pad.dm .tds-ph,.tds-pad.dm .tds-z{opacity:0}
.tds-rs{position:absolute;inset:0;pointer-events:none;z-index:1}
.tds-r{position:absolute;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;border:1.5px solid var(--ch);opacity:.65;animation:tds-r .6s cubic-bezier(.18,.68,.28,1) forwards}
.tds-r.sf{border-color:rgba(20,20,19,.3);animation-duration:.46s}
@keyframes tds-r{0%{transform:scale(.5);opacity:.62}100%{transform:scale(7.4);opacity:0}}
.tds-ov{position:absolute;inset:0;z-index:3;display:flex;align-items:center;justify-content:center;background:rgba(224,219,207,.36);opacity:0;pointer-events:none;transition:opacity .09s}
.tds-pad.dm .tds-ov{opacity:1}
.tds-fg{position:absolute;width:36px;height:50px;margin:-25px 0 0 -18px;border-radius:999px;border:1.5px solid rgba(61,58,52,.28);background:radial-gradient(circle,rgba(61,58,52,.14),rgba(61,58,52,.03) 70%,transparent);transform:rotate(-8deg)}
.tds-dp{position:relative;font:600 .72rem var(--fm);letter-spacing:.05em;color:#f7f6f1;background:rgba(20,20,19,.86);padding:.32rem .75rem;border-radius:999px}
.tds-ctrls{margin-bottom:.95rem}
.tds-cg{gap:.45rem;flex-wrap:wrap}
.tds-lb{font:400 .66rem var(--fm);letter-spacing:.09em;text-transform:uppercase;color:var(--if)}
.tds-seg{display:inline-flex;background:var(--s);border:1px solid var(--l);border-radius:10px;padding:2px;gap:2px}
.tds-seg button{border:0;background:none;color:var(--is);font-size:.78rem;font-weight:500;padding:.29rem .6rem;border-radius:7px;white-space:nowrap;transition:.12s}
.tds-seg button:hover{color:var(--i)}
.tds-seg button[aria-pressed="true"]{background:#fff;color:var(--i);box-shadow:0 1px 2px rgba(20,20,19,.1)}
.tds-kt{display:flex;align-items:flex-end;gap:.5rem;margin-bottom:.48rem}
.tds-pp{flex:1 1 auto;display:grid;grid-template-columns:repeat(6,1fr);gap:.36rem;align-items:end;height:88px}
.tds-p{
  position:relative;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  padding:0 0 .35rem;border-radius:9px 9px 6px 6px;border:1px solid #c9c3b5;
  background:linear-gradient(90deg,#e3ded2,#f5f2eb 36%,#dad4c6);color:var(--is);touch-action:manipulation;
  transition:transform .14s cubic-bezier(.2,1.2,.3,1),background .12s,box-shadow .14s;
}
.tds-p::before{content:"";position:absolute;top:4px;left:14%;right:14%;height:5px;border-radius:999px;background:rgba(20,20,19,.14)}
.tds-p:hover{border-color:#a9a292}
.tds-p[data-i="0"]{height:88px}.tds-p[data-i="1"]{height:80px}.tds-p[data-i="2"]{height:72px}
.tds-p[data-i="3"]{height:65px}.tds-p[data-i="4"]{height:58px}.tds-p[data-i="5"]{height:52px}
.tds-p.hi{transform:translateY(-4px);border-color:#9e3f21;background:linear-gradient(90deg,#b44c2b,#d96f4c 38%,#a64223);color:#fff;box-shadow:0 6px 14px -6px rgba(184,80,46,.55);transition-duration:.03s}
.tds-p.hi::before{background:rgba(255,255,255,.35)}
.tds-p .n{font:600 .69rem/1.1 var(--fm)}.tds-p .k{font:400 .59rem var(--fm);opacity:.62;margin-top:2px}
.tds-bl{
  flex:0 0 110px;height:88px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.16rem;
  border-radius:12px;border:1px solid #d1b589;background:linear-gradient(155deg,#f8eedc,#ebd8b8);
  color:#3c2d16;touch-action:manipulation;transition:transform .14s cubic-bezier(.2,1.2,.3,1),box-shadow .15s;
}
.tds-bl:hover{border-color:#b8945e}
.tds-bl.hi{transform:scale(1.03);background:linear-gradient(155deg,#fff3db,#e9b574);border-color:var(--c);box-shadow:0 0 0 3px rgba(194,90,56,.22),0 8px 18px -8px rgba(184,118,22,.5);transition-duration:.03s}
.tds-blt{font:700 .75rem var(--fm);letter-spacing:.05em}
.tds-blh{font:400 .65rem var(--fm);font-variant-numeric:tabular-nums;opacity:.82}
.tds-blk{font:400 .59rem var(--fm);opacity:.6}
.tds-dr{display:grid;grid-template-columns:repeat(7,1fr);gap:.32rem;margin-bottom:.85rem}
.tds-d{
  display:flex;align-items:center;justify-content:center;gap:.22rem;height:32px;padding:0 .22rem;
  border-radius:8px;border:1px solid var(--l);background:var(--s);color:var(--is);
  font-size:.74rem;font-weight:500;touch-action:manipulation;transition:.14s;
}
.tds-d:hover{border-color:#b5afa0;color:var(--i)}
.tds-d kbd{font:400 .61rem var(--fm);opacity:.58}
.tds-d.hi{background:var(--i);border-color:var(--i);color:#f7f6f1;transform:translateY(1px);transition-duration:.025s}
.tds-d.hi kbd{opacity:.78}
.tds-th{display:flex;align-items:center;gap:.6rem;padding-top:.7rem;border-top:1px solid var(--l)}
.tds-tt{position:relative;flex:1 1 auto;height:7px;border-radius:999px;background:#e6e2d6;overflow:hidden}
.tds-tf{position:absolute;inset:0;border-radius:999px;background:linear-gradient(90deg,#2f7a4d,#5f8e3d 38%,#c4841c 68%,#c25a38);clip-path:inset(0 100% 0 0);-webkit-clip-path:inset(0 100% 0 0);transition:clip-path .09s linear,-webkit-clip-path .09s linear}
.tds-tw{position:absolute;top:0;bottom:0;width:1.5px;background:rgba(20,20,19,.32);pointer-events:none}
.tds-tv{font:400 .7rem var(--fm);font-variant-numeric:tabular-nums;color:var(--g);flex:0 0 auto;min-width:9.2rem;text-align:right}
.tds-tv.wm{color:var(--a)}.tds-tv.ht{color:var(--c)}
.tds-cmd{margin-top:.62rem;display:flex;align-items:center;gap:.6rem;background:#191816;color:#f0eee6;border-radius:12px;padding:.55rem .62rem .55rem .9rem;border:1px solid #2b2926}
.tds-cmd code{flex:1 1 auto;min-width:0;overflow-x:auto;white-space:nowrap;font:400 .73rem var(--fm);color:#ece9df;background:none;border:0;padding:2px 0;scrollbar-width:thin}
.tds-cp{flex:0 0 auto;font-family:var(--fm)!important;font-size:.71rem;font-weight:600;color:#f7f6f1;background:rgba(240,238,230,.12);border:1px solid rgba(240,238,230,.22);border-radius:8px;padding:.32rem .7rem;transition:.14s}
.tds-cp:hover{background:rgba(240,238,230,.2)}
.tds-cp.ok{background:var(--c);border-color:var(--c);color:#fff}
@media(max-width:640px){
  .tds-sim{padding:.9rem .85rem;border-radius:15px}
  .tds-ios{display:block;width:100%}
  .tds-load{margin-left:0}
  .tds-tr{flex-wrap:wrap;gap:.5rem .6rem}
  .tds-pc{flex:1 1 175px}
  .tds-st{padding:.68rem}
  .tds-pad{height:106px}
  .tds-ph{font-size:.75rem;padding:.2rem .52rem;text-align:center}
  .tds-bl{flex:0 0 84px}.tds-blt{font-size:.7rem}.tds-blh{font-size:.59rem}
  .tds-dr{grid-template-columns:repeat(4,1fr)}.tds-d kbd{display:none}
  .tds-tv{min-width:7rem;font-size:.66rem}
}
@media(max-width:420px){.tds-seg button{font-size:.72rem;padding:.27rem .46rem}.tds-p .n{font-size:.62rem}}
"""


def _widget_markup(include_intro: bool) -> str:
    intro = (
        '<p class="tds-note">No Mac nearby? Try the interactive browser preview below, '
        "including the bare-wood versus folded-towel switch and hold-to-mute glass.</p>\n"
        if include_intro
        else ""
    )
    tbtns = "".join(
        f'<button type="button" class="tds-pill{" on" if i == 0 else ""}" '
        f'data-t="{i}" aria-pressed="{"true" if i == 0 else "false"}">{label}</button>'
        for i, (_, label) in enumerate(EMBEDDED_PRESETS)
    )
    pipes = "".join(
        f'<button type="button" class="tds-p" data-v="pvc_{i + 1}" data-i="{i}" '
        f'aria-label="PVC tube {i + 1} (key {i + 1})"><span class="n"></span>'
        f'<span class="k">{i + 1}</span></button>'
        for i in range(6)
    )
    drums = "".join(
        f'<button type="button" class="tds-d" data-v="{v}" aria-label="{nm} (key {k})">'
        f"{nm} <kbd>{k}</kbd></button>"
        for v, nm, k in (
            ("kick", "Kick", "K"), ("snare", "Snare", "S"), ("rimshot", "Rim", "R"),
            ("hat_closed", "Hat", "H"), ("tom_mid", "Tom", "T"),
            ("cowbell", "Cowbell", "C"), ("crash", "Crash", "X"),
        )
    )
    return _min_html(f"""
<div class="tds-w" data-tds>
{intro}<section class="tds-sim" aria-label="Interactive Magic Trackpad audio preview">
<div class="tds-top">
<span class="tds-badge"><span class="tds-dot" aria-hidden="true"></span>Browser audio preview · Clone on macOS to vibrate real glass</span>
<span class="tds-ios">Turn off silent switch on iPhone</span>
</div>
<div class="tds-tracks" role="group" aria-label="Track selector">{tbtns}<button type="button" class="tds-pill tds-cust" data-t="c" aria-pressed="false"></button><button type="button" class="tds-pill tds-load" data-a="ld" title="Open presets/silver-bells.json or a custom score JSON locally">Load .json</button><input type="file" accept=".json,application/json" data-f hidden /></div>
<div class="tds-err" data-er role="alert"></div>
<div class="tds-tr">
<button type="button" class="tds-play" data-a="pl" aria-label="Play"><svg viewBox="0 0 12 14" aria-hidden="true" data-ip><path d="M1 1.2v11.6L11 7z"/></svg><svg viewBox="0 0 12 12" aria-hidden="true" data-is style="display:none"><rect x="1.5" y="1.5" width="9" height="9" rx="1.4"/></svg><span data-pl>Play</span></button>
<div class="tds-pc">
<div class="tds-m"><span class="tds-sec" data-sc>Act 1: Bare Glass Bells</span><span class="tds-tm" data-tm>0:00 / 0:40</span></div>
<div class="tds-bh" data-bh role="slider" tabindex="0" aria-label="Playback position" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="tds-bar"><div class="tds-bf" data-bf></div><div class="tds-bt" data-bt></div></div></div>
</div>
<button type="button" class="tds-ci" data-a="ci" aria-pressed="false" title="Include 1-bar rimshot count-in">Count-in</button>
</div>
<div class="tds-st" data-st data-s="wood">
<div class="tds-pad" data-pd role="button" tabindex="0" aria-label="Virtual Magic Trackpad. Tap to play notes; hold while playing to mute.">
<span class="tds-z tds-zt">Bells</span><span class="tds-zm" aria-hidden="true"></span><span class="tds-z tds-zb">PVC pipes</span>
<div class="tds-rs" data-rs aria-hidden="true"></div>
<span class="tds-ph" data-ph>Tap glass to play · Hold while playing to mute</span>
<div class="tds-ov" aria-hidden="true"><span class="tds-fg" data-f1 style="left:46%;top:54%"></span><span class="tds-fg" data-f2 style="left:54%;top:49%"></span><span class="tds-dp">DAMPED (fingers on glass)</span></div>
</div>
</div>
<div class="tds-ctrls">
<div class="tds-cg"><span class="tds-lb">Surface</span><div class="tds-seg" role="group" aria-label="Desk surface"><button type="button" data-sb="wood" aria-pressed="true" title="Resonant ~950 Hz Force Touch boost, roll-off below 150 Hz">Bare Wood</button><button type="button" data-sb="towel" aria-pressed="false" title="Muffled ~700 Hz low-pass, -10 dB gain">Folded Towel</button><button type="button" data-sb="air" aria-pressed="false" title="Thin midrange bandpass, -16 dB gain">Mid-Air</button></div></div>
<div class="tds-cg"><span class="tds-lb">Glass EQ</span><div class="tds-seg" role="group" aria-label="Glass frequency response"><button type="button" data-eb="glass" aria-pressed="true" title="Modeled on default_glass_profile.json with <150 Hz roll-off">Trackpad Glass</button><button type="button" data-eb="flat" aria-pressed="false" title="Uncolored flat additive synthesis output">Flat</button></div></div>
</div>
<div class="tds-kit" aria-label="Playable mini kit">
<div class="tds-kt"><div class="tds-pp">{pipes}</div><button type="button" class="tds-bl" data-v="bell" aria-label="Tubular bell chime (key B)"><span class="tds-blt">★ BELL</span><span class="tds-blh" data-bhz>Bb4 · 466 Hz</span><span class="tds-blk">key B</span></button></div>
<div class="tds-dr">{drums}</div>
</div>
<div class="tds-th" title="Rolling 5-second actuator load: mean(level^2) against the Issue #15 safety cap"><span class="tds-lb">5s thermal</span><div class="tds-tt"><div class="tds-tf" data-tf></div><div class="tds-tw" data-tw style="left:63.6%" title="Warn threshold (0.35)"></div></div><span class="tds-tv" data-tv>0.00 / 0.55 · cool</span></div>
</section>
<div class="tds-cmd"><code data-cm>{html.escape(CLONE_CMD)}</code><button type="button" class="tds-cp" data-a="cp">Copy</button></div>
</div>
""")


WIDGET_JS_TEMPLATE = r"""(() => {
"use strict";
const D = __DATA_JSON__, V = D.v, R = D.r, G = D.g;
const SL = 0.004, MT = 6, TS = 1250, HA = 0.85, HD = 0.60, TW = 0.35, BT = 0.42, MH = 3951;
const DP = [293.66, 349.23, 392, 440, 523.25, 587.33];
const DD = {
  kick:.14, sub_kick:.22, snare:.16, rimshot:.065, hat_closed:.048, hat_open:.24,
  crash:.48, clap:.145, tom_high:.175, tom_mid:.2, tom_floor:.235, cowbell:.145,
  pvc_1:.19, pvc_2:.19, pvc_3:.19, pvc_4:.19, pvc_5:.19, pvc_6:.19, bell:.32
};
const RT = {
  single:[[0,1,0]], flam:[[-18,.45,0],[0,1,0]], drag:[[-36,.35,0],[-18,.45,0],[0,1,0]],
  double:[[0,1,0],[32,.72,0]], buzz:[[0,1,0],[20,.75,0],[40,.55,1],[60,.38,1]]
};
// Unified partial table (matches tools/render_wav.py 1-to-1 for both thermal sim & synth).
// Tonal partial: [baseMul, envAdd, envMul, fTau, amp, aTau, cut, fixedHz]
const VS = {
  kick:{f:118,g:.65,s:.78,p:[[1,420,0,.014,.92,.042,0,0],[2,840,0,.014,.30,.028,0,0],[0,0,0,0,.58,.004,.012,1850]]},
  sub_kick:{f:102,g:.45,s:.86,p:[[1,180,0,.026,.90,.075,0,0],[2,360,0,.026,.28,.055,0,0]]},
  snare:{f:215,g:.35,s:.82,ns:["sn",.85,[[.52,.045],[.44,.040]]],p:[[1,120,0,.010,.68,.028,.095,0]]},
  rimshot:{f:940,g:.55,s:.82,p:[[1,0,0,0,.82,.016,0,0],[1.83,0,0,0,.58,.012,0,0]]},
  hat_closed:{f:0,g:0,s:1,ch:1,ns:["hc",.82,[[.52,.011],[.44,.009]]],p:[]},
  hat_open:{f:0,g:0,s:1,op:1,ns:["ho",.78,[[.46,.085],[.40,.075],[.22,.060]]],p:[]},
  crash:{f:0,g:0,s:.8,ns:["cr",.78,[[.42,.165],[.40,.150],[.34,.130]]],p:[[0,0,0,0,.45,.008,.016,1180]]},
  clap:{f:0,g:0,s:1,cp:1,ns:["cl",.90,[]],p:[]},
  tom_high:{f:310,g:0,s:.86,p:[[1,125,0,.018,.82,.052,0,0],[1.59,198.75,0,.018,.34,.030,0,0]]},
  tom_mid:{f:230,g:0,s:.86,p:[[1,95,0,.020,.84,.060,0,0],[1.59,151.05,0,.020,.34,.034,0,0]]},
  tom_floor:{f:162,g:0,s:.86,p:[[1,70,0,.024,.86,.072,0,0],[1.59,111.3,0,.024,.38,.042,0,0]]},
  cowbell:{f:562,g:0,s:.85,p:[[1,0,0,0,.72,.042,0,0],[1.5036,0,0,0,.64,.036,0,0],[3.12,0,0,0,.35,.004,.010,0]]},
  bell:{f:880,g:.18,s:.84,p:[[1,0,0,0,.90,.135,0,0],[2,0,0,0,.38,.065,0,0],[2.756,0,0,0,.24,.032,0,0],[4,0,0,0,.32,.004,.010,0]]},
  pvc:{f:392,g:.30,s:.84,p:[[1,0,.14,.009,.88,.062,0,0],[3,0,.14,.009,.42,.026,0,0],[2.15,0,0,0,.45,.005,.014,-480]]}
};
const NN = ["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"];
const hzN = (h) => {
  if (!h || h <= 0) return "";
  const m = Math.round(69 + 12 * Math.log2(h / 440));
  return NN[((m % 12) + 12) % 12] + (Math.floor(m / 12) - 1);
};
const fmtT = (s) => {
  const k = Math.max(0, Math.round(s)), m = (k / 60) | 0, r = k % 60;
  return m + ":" + (r < 10 ? "0" : "") + r;
};
const rng = (si, ei, ch) => {
  let x = (Math.imul(si, 0x9e3779b1) ^ Math.imul(ei, 0x85ebca77) ^ Math.imul(ch, 0xc2b2ae3d) ^ 0x27d4eb2f) >>> 0;
  x = Math.imul(x ^ (x >>> 15), 0x85ebca6b) >>> 0;
  x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35) >>> 0;
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
};
const clapEnv = (a) => a < 0.028
  ? Math.max(Math.exp(-a / 0.004), 0.9 * Math.exp(-Math.abs(a - 0.01) / 0.004), 0.85 * Math.exp(-Math.abs(a - 0.021) / 0.004))
  : 0.78 * Math.exp(-(a - 0.021) / 0.036);
const swing = (st, sw) => {
  if (sw <= 0) return st;
  const p = Math.floor(st / 2), r = st - 2 * p;
  return 2 * p + (r <= 1 ? r * (1 + sw) : 1 + sw + (r - 1) * (1 - sw));
};
const eScale = (e) => 0.72 + 0.07 * e;
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

function unpack(p) {
  return {
    slug: p.slug, label: p.label, title: p.title,
    timing: { bpm: p.t[0], swing: p.t[1], ci: p.t[2], bars: p.t[3] },
    safety: { amp: p.s[0], cap: p.s[1] },
    pvc: { name: p.pvc[0], hz: p.pvc[1] },
    sec: p.sec.map((s) => ({ a: s[0], b: s[1], l: s[2], e: s[3] })),
    pat: p.pat.map((hs) => hs.map((r) => [r[0], V[r[1]], r[2], r[3] || 0, r[4] || 0, r[5] ? R[r[5]] : "single"])),
    arr: p.arr, bm: p.bm, bs: p.bs
  };
}

function normUser(raw, fn) {
  if (!raw || typeof raw !== "object") throw new Error("JSON root must be an object.");
  const t = raw.timing;
  if (!t || !(Number(t.bpm) > 0) || !(Number(t.total_bars) > 0)) throw new Error("Missing timing.bpm or timing.total_bars.");
  if (!raw.patterns || typeof raw.patterns !== "object" || !Array.isArray(raw.arrangement)) throw new Error("Missing patterns or arrangement.");
  const keys = Object.keys(raw.patterns), ki = {};
  const bHz = [];
  const pat = keys.map((k, i) => {
    ki[k] = i;
    const hs = raw.patterns[k].hits;
    if (!Array.isArray(hs)) throw new Error("Pattern " + k + " missing hits.");
    return hs.map((h) => {
      if (!DD[h.voice]) throw new Error("Unsupported voice: " + h.voice);
      if (h.voice === "bell" && h.hz) bHz.push(Number(h.hz));
      return [Number(h.step), String(h.voice), Number(h.vel), h.hz ? Number(h.hz) : 0, h.dur_ms ? Number(h.dur_ms) : 0, String(h.rudiment || "single")];
    });
  });
  const arr = raw.arrangement.map((e) => {
    if (ki[e.pattern] === undefined) throw new Error("Unknown pattern: " + e.pattern);
    return e.energy_override != null ? [Number(e.bar), ki[e.pattern], Number(e.energy_override)] : [Number(e.bar), ki[e.pattern]];
  });
  const sec = Array.isArray(raw.structure) && raw.structure.length
    ? raw.structure.map((s, i) => ({ a: Number(s.bar_start) || 1, b: Number(s.bar_end) || Number(t.total_bars) + 1, l: String(s.label || "Section " + (i + 1)), e: Number.isFinite(Number(s.energy)) ? Number(s.energy) : 3 }))
    : [{ a: 1, b: Number(t.total_bars) + 1, l: "Full Track", e: 3 }];
  const uq = Array.from(new Set(bHz.map((x) => Math.round(x * 100) / 100))).sort((a, b) => a - b);
  const bs = uq.length >= 4 ? Array.from({ length: 8 }, (_, i) => uq[Math.min(uq.length - 1, Math.round(i * (uq.length - 1) / 7))]) : D.tr[0].bs;
  const title = String((raw.meta && raw.meta.title) || fn.replace(/\.json$/i, ""));
  return {
    slug: String((raw.meta && raw.meta.slug) || "custom"),
    label: title.replace(/\s*\([^)]*\)\s*$/, "").slice(0, 22) || "Custom",
    title,
    timing: { bpm: Number(t.bpm), swing: clamp(Number(t.swing || 0), 0, 0.35), ci: Math.max(0, Number(t.count_in_bars || 0) | 0), bars: Number(t.total_bars) | 0 },
    safety: { amp: Number((raw.safety && raw.safety.max_amp) || 0.75), cap: Number((raw.safety && raw.safety.max_rolling_duty_5s) || 0.55) },
    pvc: { name: String((raw.pvc_tuning && raw.pvc_tuning.scale_name) || ""), hz: (raw.pvc_tuning && raw.pvc_tuning.tubes_hz) || DP.slice() },
    sec, pat, arr, bm: bHz.length >= 4 ? bHz.slice(0, 12) : bs.slice(0, 6), bs
  };
}

function resolvePvc(sc) {
  const sn = sc.pvc.name.trim().toLowerCase();
  const base = Array.isArray(sc.pvc.hz) && sc.pvc.hz.length === 6 ? sc.pvc.hz.map(Number) : DP.slice();
  if ((sn === "glass_calibrated" || sn === "auto") && G.r.length === 6) return G.r.map((f) => Math.round(clamp(f, 180, 1800) * 100) / 100);
  return base.map((f) => {
    let tf = f, nd = null, nr = 9;
    for (const d of G.d) { const r = Math.abs(f - d) / Math.max(d, 1); if (r < nr) { nr = r; nd = d; } }
    if (nd !== null && nr <= 0.04) tf = f * (1 + (f >= nd ? 0.035 : -0.035));
    else if (G.p.length) {
      let np = G.p[0], pr = 9;
      for (const p of G.p) { const r = Math.abs(f - p) / Math.max(p, 1); if (r < pr) { pr = r; np = p; } }
      const rel = (np - f) / Math.max(f, 1);
      if (Math.abs(rel) <= 0.04) tf = f * (1 + clamp(rel * 0.5, -0.035, 0.035));
    }
    return Math.round(clamp(tf, 180, 1800) * 100) / 100;
  });
}

function expand(sc, withCi) {
  const t = sc.timing, s16 = 15 / t.bpm, bS = 16 * s16, ci = withCi ? t.ci : 0, off = ci * bS, dur = (ci + t.bars) * bS;
  const bm = new Map();
  sc.sec.forEach((s, i) => { for (let b = s.a; b < s.b; b++) bm.set(b, [i, s.e]); });
  const raw = [];
  let id = 0;
  for (let c = 0; c < ci; c++) {
    for (let k = 0; k < 4; k++) {
      const ht = c * bS + k * 4 * s16;
      raw.push({ id: id++, t: ht, e: ht + DD.rimshot, v: "rimshot", vel: Math.min(1, (k ? 0.62 : 0.78) * eScale(3)), hz: 0, bz: 0, gm: 1 });
    }
  }
  sc.arr.slice().sort((a, b) => a[0] - b[0]).forEach((en) => {
    const hs = sc.pat[en[1]];
    if (!hs) return;
    for (const h of hs) {
      const [st, vc, rv, hz, dm, rd] = h;
      const ab = en[0] + Math.floor(st / 16), info = bm.get(ab) || [0, 3];
      const sv = Math.min(1, rv * eScale(en.length > 2 ? en[2] : info[1]));
      const bt = off + (en[0] - 1) * bS + swing(st, t.swing) * s16;
      const ds = dm ? dm / 1000 : DD[vc];
      for (const [om, ml, bz] of (RT[rd] || RT.single)) {
        const tt = Math.max(0, bt + om / 1000);
        raw.push({ id: id++, t: tt, e: tt + ds, v: vc, vel: clamp(sv * ml, 0.02, 1), hz, bz, gm: 1 });
      }
    }
  });
  raw.sort((a, b) => (a.t - b.t) || (a.id - b.id));
  let oh = [];
  for (const ev of raw) {
    if (ev.v === "hat_open") oh.push(ev);
    else if (ev.v === "hat_closed") {
      const nx = [];
      for (const o of oh) { if (o.e > ev.t) o.e = ev.t; if (o.e > ev.t) nx.push(o); }
      oh = nx;
    }
  }
  return { events: raw.filter((e) => e.e > e.t + 1e-6), dur, bS, off };
}

function simThermal(sc, ex) {
  const mA = Math.min(sc.safety.amp || 0.75, 0.75, HA);
  const cap = clamp(sc.safety.cap || 0.55, 0.1, HD);
  const ss = Math.min(cap * 0.85, Math.max(TW, cap - 0.1));
  const rel = Math.min(cap * 0.92, Math.max(TW + 0.03, cap - 0.05));
  let end = ex.dur;
  for (const e of ex.events) if (e.e > end) end = e.e;
  const ns = Math.ceil(Math.max(ex.dur, end + 0.06) / SL), str = 5;
  const curve = new Float32Array(Math.ceil(ns / str));
  const win = new Float32Array(TS);
  let wi = 0, sqS = 0, hard = false, ci = 0;
  const act = [], amps = [], kept = [];
  for (let si = 0; si < ns; si++) {
    const t = si * SL, ct = sqS / TS;
    while (ci < ex.events.length && ex.events[ci].t <= t + 1e-6) {
      const ev = ex.events[ci++];
      if (ev.bz && ct > BT) continue;
      if (hard) ev.gm = ev.vel >= 0.85 ? 0.45 : 0;
      else if (ct > ss) ev.gm = 1 - 0.5 * Math.min(1, (ct - ss) / Math.max(cap - ss, 1e-6));
      if (ev.gm > 0) { act.push(ev); kept.push(ev); }
    }
    let w = 0;
    for (let i = 0; i < act.length; i++) if (t < act[i].e) act[w++] = act[i];
    act.length = w;
    amps.length = 0;
    let acc = false;
    for (let i = 0; i < act.length; i++) {
      const ev = act[i], a = t - ev.t;
      if (a < 0) continue;
      if (a < 0.008 && ev.vel >= 0.85) acc = true;
      const sp = ev.v.startsWith("pvc_") ? VS.pvc : VS[ev.v];
      for (const p of sp.p) if (!p[6] || a < p[6]) amps.push(ev.vel * p[4] * Math.exp(-a / p[5]));
      if (sp.ns) for (const np of sp.ns[2]) amps.push(ev.vel * np[0] * Math.exp(-a / np[1]));
      if (sp.cp) { const be = clapEnv(a); amps.push(ev.vel * 0.58 * be, ev.vel * 0.48 * be); }
    }
    if (amps.length > MT) { amps.sort((a, b) => b - a); amps.length = MT; }
    let rs = 0;
    for (let i = 0; i < amps.length; i++) rs += amps[i];
    const pre = rs > 0.005 ? Math.min(1, rs) * mA : 0;
    if (hard) { if (ct < rel) hard = false; } else if (ct > cap) hard = true;
    const gov = hard ? (acc && pre > 0 ? pre * 0.45 : 0) : (ct > ss && pre > 0 ? pre * (1 - 0.5 * Math.min(1, (ct - ss) / Math.max(cap - ss, 1e-6))) : pre);
    const sq = gov * gov;
    sqS = Math.max(0, sqS - win[wi] + sq);
    win[wi] = sq;
    wi = (wi + 1) % TS;
    if (si % str === 0) curve[si / str] = sqS / TS;
  }
  return { events: kept, curve, cap, mA, step: SL * str };
}

class Synth {
  constructor() { this.c = this.bf = this.lb = this.pb = null; this.oh = []; this.sf = "wood"; this.eq = "glass"; this.dm = false; }
  up() {
    if (!this.c) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      this.c = new AC();
      this._graph();
      this._bufs();
      this.setSurf(this.sf, 1);
      this.setEq(this.eq, 1);
    }
    if (this.c.state === "suspended") {
      try { const s = this.c.createBufferSource(); s.buffer = this.c.createBuffer(1, 1, this.c.sampleRate); s.connect(this.c.destination); s.start(0); } catch (_) {}
      this.c.resume().catch(() => {});
    }
    return this.c;
  }
  _ramp(p, v, tc) {
    const t = this.c.currentTime;
    p.cancelScheduledValues(t);
    p.setValueAtTime(p.value, t);
    p.setTargetAtTime(v, t, tc);
  }
  _graph() {
    const c = this.c, mk = (ty, f, q, g) => { const n = c.createBiquadFilter(); n.type = ty; n.frequency.value = f; if (q != null) n.Q.value = q; if (g != null) n.gain.value = g; return n; };
    this.mx = c.createGain();
    this.lb = c.createGain();
    this.lb.connect(this.mx);
    this.ed = c.createGain();
    this.ew = c.createGain();
    const pe = c.createGain();
    this.mx.connect(this.ed);
    this.ed.connect(pe);
    // Glass EQ bank modeling default_glass_profile.json (<150 Hz roll-off, peaks, dead spots)
    let nd = this.mx;
    for (const a of [["highpass",155,.85],["lowshelf",290,.7,-8.5],["peaking",196,4,-5],["peaking",784,5.2,-6.5],["peaking",1100,1.1,4.2],["peaking",1940,2.2,2.4],["peaking",2637,4.2,-6.8],["highshelf",3600,.7,-3.5]]) {
      const f = mk(a[0], a[1], a[2], a[3]); nd.connect(f); nd = f;
    }
    const gm = c.createGain(); gm.gain.value = 1.18; nd.connect(gm); gm.connect(this.ew); this.ew.connect(pe);
    this.su = { hp: mk("highpass",140,.75), lp: mk("lowpass",16000,.7), p1: mk("peaking",340,.9,2.2), p2: mk("peaking",950,1.4,4.2), g: c.createGain() };
    pe.connect(this.su.hp); this.su.hp.connect(this.su.lp); this.su.lp.connect(this.su.p1); this.su.p1.connect(this.su.p2); this.su.p2.connect(this.su.g);
    this.dl = mk("lowpass", 18000, 0.75);
    this.dg = c.createGain();
    this.su.g.connect(this.dl); this.dl.connect(this.dg);
    const sh = c.createWaveShaper(), n = 2048, cv = new Float32Array(n);
    for (let i = 0; i < n; i++) { const x = i * 2 / (n - 1) - 1, ax = Math.abs(x); cv[i] = ax > 0.9 ? (x >= 0 ? 1 : -1) * (0.9 + 0.09 * Math.tanh((ax - 0.9) / 0.09)) : x; }
    sh.curve = cv; sh.oversample = "2x";
    this.dg.connect(sh); sh.connect(c.destination);
  }
  _bufs() {
    const c = this.c, sr = c.sampleRate, gl = Math.ceil(0.005 * sr), gb = c.createBuffer(1, gl, sr), gd = gb.getChannelData(0);
    for (let k = 0; k < gl; k++) { const u = (k / sr - 0.0012) / 0.00045; gd[k] = Math.abs(u) > 5 ? 0 : -u * Math.exp(-0.5 * u * u) * 1.64872127; }
    const step = (dur, sd, fn) => {
      const ln = Math.ceil(dur * sr), b = c.createBuffer(1, ln, sr), d = b.getChannelData(0), sp = Math.max(1, Math.round(SL * sr)), ph = [0,0,0], tp = 2 * Math.PI / sr;
      for (let i = 0, si = 0; i < ln; i += sp, si++) {
        const end = Math.min(ln, i + sp), ps = fn(i / sr, si, sd);
        for (let p = 0; p < ps.length; p++) {
          const [hz, a] = ps[p]; if (a <= 1e-4) continue;
          const w = hz * tp; let q = ph[p];
          for (let k = i; k < end; k++) { d[k] += a * Math.sin(q); q += w; }
          ph[p] = q % (2 * Math.PI);
        }
      }
      return b;
    };
    this.bf = {
      g: gb,
      sn: step(.45, 11, (a, si, s) => [[1450 + 1150 * rng(si, s, 1), .52 * Math.exp(-a / .045)], [2400 + 1350 * rng(si, s, 2), .44 * Math.exp(-a / .040)]]),
      hc: step(.18, 23, (a, si, s) => [[3100 + 780 * rng(si, s, 1), .52 * Math.exp(-a / .011)], [3620 + 330 * rng(si, s, 2), .44 * Math.exp(-a / .009)]]),
      ho: step(.65, 37, (a, si, s) => [[2850 + 900 * rng(si, s, 1), .46 * Math.exp(-a / .085)], [3450 + 500 * rng(si, s, 2), .40 * Math.exp(-a / .075)], [2180 + 180 * rng(si, s, 3), .22 * Math.exp(-a / .060)]]),
      cr: step(.95, 53, (a, si, s) => [[1950 + 950 * rng(si, s, 1), .42 * Math.exp(-a / .165)], [2750 + 1100 * rng(si, s, 2), .40 * Math.exp(-a / .150)], [3350 + 600 * rng(si, s, 3), .34 * Math.exp(-a / .130)]]),
      cl: step(.32, 71, (a, si, s) => { const e = clapEnv(a); return [[1050 + 650 * rng(si, s, 1), .58 * e], [1750 + 1100 * rng(si, s, 2), .48 * e]]; })
    };
  }
  reset() {
    if (!this.c) return;
    if (this.pb) {
      const o = this.pb, t = this.c.currentTime;
      try { o.gain.cancelScheduledValues(t); o.gain.setValueAtTime(o.gain.value, t); o.gain.linearRampToValueAtTime(0, t + 0.014); setTimeout(() => { try { o.disconnect(); } catch (_) {} }, 35); } catch (_) {}
    }
    this.oh = [];
    this.pb = this.c.createGain();
    this.pb.connect(this.mx);
  }
  setSurf(m, ins) {
    this.sf = m; if (!this.c) return;
    const tc = ins ? 0.001 : 0.025, z = m === "towel" ? [120,.7,700,.8,.8,-2,1,.316] : m === "air" ? [580,1.35,1850,1.35,-6,2,2.2,.165] : [140,.75,16000,.7,2.2,4.2,1.4,1];
    this._ramp(this.su.hp.frequency, z[0], tc); this._ramp(this.su.hp.Q, z[1], tc);
    this._ramp(this.su.lp.frequency, z[2], tc); this._ramp(this.su.lp.Q, z[3], tc);
    this._ramp(this.su.p1.gain, z[4], tc); this._ramp(this.su.p2.gain, z[5], tc);
    this._ramp(this.su.p2.Q, z[6], tc); this._ramp(this.su.g.gain, z[7], tc);
  }
  setEq(m, ins) {
    this.eq = m; if (!this.c) return;
    const tc = ins ? 0.001 : 0.018, w = m === "glass" ? 1 : 0;
    this._ramp(this.ew.gain, w, tc); this._ramp(this.ed.gain, 1 - w, tc);
  }
  setDamp(on) {
    this.dm = on; if (!this.c) return;
    this._ramp(this.dl.frequency, on ? 420 : 18000, 0.012);
    this._ramp(this.dg.gain, on ? 0.14 : 1, 0.012);
  }
  choke(wh) {
    const kp = [];
    for (const o of this.oh) {
      if (o.a <= wh && o.b > wh) {
        try { o.g.gain.cancelScheduledValues(wh); o.g.gain.setValueAtTime(o.g.gain.value, wh); o.g.gain.linearRampToValueAtTime(0, wh + 0.004); o.s.stop(wh + 0.006); } catch (_) {}
      } else if (o.a > wh) kp.push(o);
    }
    this.oh = kp;
  }
  hit(vc, vel, hz, ds, wh, pvc, live, mA) {
    const c = this.c; if (!c) return;
    const isP = vc.startsWith("pvc_"), sp = isP ? VS.pvc : VS[vc];
    if (!sp) return;
    if (sp.ch) this.choke(wh);
    const f0 = hz || (isP ? pvc[parseInt(vc.slice(4), 10) - 1] : sp.f) || 392;
    const v = clamp(vel, 0.02, 1), dur = Math.max(0.012, ds || DD[vc] || 0.16), st = wh + dur + 0.005, m = (mA || 0.75) * 0.44;
    const eb = c.createGain();
    eb.gain.setValueAtTime(m, wh);
    eb.gain.setValueAtTime(m, wh + Math.max(0.004, dur - 0.004));
    eb.gain.linearRampToValueAtTime(0, st);
    eb.connect(live ? this.lb : (this.pb || (this.reset(), this.pb)));
    for (const p of sp.p) {
      const [bm, ea, em, ft, am, at, cut, fx] = p;
      const fe = fx > 0 ? fx : bm * f0 + (fx < 0 ? -fx : 0);
      const fs = fx > 0 ? fx : fe + ea + (em ? fe * em : 0);
      const o = c.createOscillator(), g = c.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(Math.min(MH, fs), wh);
      if (ft && fs !== fe) o.frequency.setTargetAtTime(Math.min(MH, fe), wh, ft);
      const a0 = v * am * sp.s;
      g.gain.setValueAtTime(a0, wh);
      g.gain.setTargetAtTime(0.0001, wh, at);
      const en = cut ? Math.min(st, wh + cut) : st;
      if (cut) {
        g.gain.setValueAtTime(a0 * Math.exp(-Math.max(0, cut - 0.002) / at), wh + Math.max(0.001, cut - 0.002));
        g.gain.linearRampToValueAtTime(0, en);
      }
      o.connect(g); g.connect(eb); o.start(wh); o.stop(en + 0.002);
    }
    if (sp.g) {
      const s = c.createBufferSource(), g = c.createGain();
      s.buffer = this.bf.g; g.gain.setValueAtTime(sp.g * v * 0.42, wh);
      s.connect(g); g.connect(eb); s.start(wh);
    }
    if (sp.ns) {
      const s = c.createBufferSource(), g = c.createGain();
      s.buffer = this.bf[sp.ns[0]]; g.gain.setValueAtTime(v * sp.ns[1], wh);
      s.connect(g); g.connect(eb); s.start(wh); s.stop(st + 0.002);
      if (sp.op) this.oh.push({ s, g, a: wh, b: st });
    }
  }
}

function init(rt) {
  const $ = (s) => rt.querySelector(s), $$ = (s) => Array.from(rt.querySelectorAll(s));
  const sim = $(".tds-sim"), au = new Synth(), bi = D.tr.map(unpack);
  let cust = null, sc = bi[0], pvc = resolvePvc(sc), withCi = false, cm = null;
  let play = false, gen = 0, stT = 0, pos = 0, cur = 0, tm = null, raf = null, bSt = 0, lRp = 0, pdDn = false, pdTm = null;
  const LN = 250, lR = new Float32Array(LN);
  let lI = 0, lS = 0, lT = performance.now(), lP = 0;
  const btns = new Map(), htm = new Map();
  $$("[data-v]").forEach((e) => btns.set(e.dataset.v, e));
  const cb = $('[data-t="c"]'), er = $("[data-er]"), se = $("[data-sc]"), tme = $("[data-tm]");
  const bh = $("[data-bh]"), bf = $("[data-bf]"), bt = $("[data-bt]"), pb = $('[data-a="pl"]');
  const pl = $("[data-pl]"), ip = $("[data-ip]"), is = $("[data-is]"), st = $("[data-st]");
  const pd = $("[data-pd]"), rs = $("[data-rs]"), ph = $("[data-ph]"), f1 = $("[data-f1]"), f2 = $("[data-f2]");
  const bhz = $("[data-bhz]"), tf = $("[data-tf]"), tw = $("[data-tw]"), tv = $("[data-tv]");

  const err = (m) => { er.textContent = m || ""; er.classList.toggle("on", !!m); };
  const flash = (v, hz) => {
    const k = v === "sub_kick" ? "kick" : v === "clap" ? "snare" : v === "hat_open" ? "hat_closed" : (v === "tom_high" || v === "tom_floor") ? "tom_mid" : v;
    const e = btns.get(k);
    if (e) { e.classList.add("hi"); clearTimeout(htm.get(k)); htm.set(k, setTimeout(() => e.classList.remove("hi"), 125)); }
    if (v === "bell" && hz) bhz.textContent = hzN(hz) + " · " + Math.round(hz) + " Hz";
  };
  const rip = (x, y, sf) => {
    const now = performance.now();
    if (sf && now - lRp < 95) return;
    if (sf) lRp = now;
    if (rs.childElementCount > 10) rs.firstElementChild.remove();
    const d = document.createElement("span");
    d.className = sf ? "tds-r sf" : "tds-r";
    d.style.left = x + "%"; d.style.top = y + "%";
    d.addEventListener("animationend", () => d.remove(), { once: true });
    rs.appendChild(d);
  };
  const updBell = () => { const h = sc.bm[bSt % sc.bm.length] || 466.16; bhz.textContent = hzN(h) + " · " + Math.round(h) + " Hz"; };
  const secAt = (p) => {
    if (!cm) return sc.sec[0].l;
    if (p < cm.off) return "Count-in (4 rimshots)";
    const b = Math.floor((p - cm.off) / cm.bS) + 1;
    for (const s of sc.sec) if (b >= s.a && b < s.b) return s.l;
    return sc.sec[sc.sec.length - 1].l;
  };
  const drawProg = (p) => {
    const d = cm ? cm.dur : 1, pc = clamp(p / d * 100, 0, 100);
    bf.style.width = pc.toFixed(2) + "%";
    bh.setAttribute("aria-valuenow", String(Math.round(pc)));
    tme.textContent = fmtT(p) + " / " + fmtT(d);
    se.textContent = secAt(p);
  };
  const drawTh = (v) => {
    const cap = cm ? cm.cap : 0.55, r = (100 - clamp(v / cap * 100, 0, 100)).toFixed(1) + "%";
    tf.style.clipPath = tf.style.webkitClipPath = "inset(0 " + r + " 0 0)";
    const tg = v >= cap * 0.85 ? "cap" : v >= TW * 0.72 ? "warm" : "cool";
    tv.textContent = v.toFixed(2) + " / " + cap.toFixed(2) + " · " + tg;
    tv.className = "tds-tv" + (tg === "cap" ? " ht" : tg === "warm" ? " wm" : "");
  };
  const build = () => {
    const ex = expand(sc, withCi);
    cm = Object.assign(ex, simThermal(sc, ex));
    bt.textContent = "";
    const addTk = (s) => { if (s > 0.05 && s < cm.dur - 0.05) { const i = document.createElement("i"); i.style.left = (s / cm.dur * 100).toFixed(2) + "%"; bt.appendChild(i); } };
    addTk(cm.off);
    sc.sec.forEach((s) => addTk(cm.off + (s.a - 1) * cm.bS));
    tw.style.left = Math.min(98, TW / cm.cap * 100).toFixed(1) + "%";
    pvc.forEach((h, i) => { const e = btns.get("pvc_" + (i + 1)); if (e) e.querySelector(".n").textContent = hzN(h); });
    updBell(); drawProg(pos); drawTh(0);
  };
  const stepLive = (now) => {
    const dt = (now - lT) / 1000;
    if (dt < 0.02) return lS / LN;
    const n = Math.min(LN, Math.floor(dt / 0.02));
    lT += n * 20;
    for (let i = 0; i < n; i++) {
      const lv = Math.min(1, lP), sq = lv * lv;
      lS = Math.max(0, lS - lR[lI] + sq); lR[lI] = sq; lI = (lI + 1) % LN;
      lP *= 0.72; if (lP < 0.005) lP = 0;
    }
    return lS / LN;
  };
  const sched = () => {
    if (!play || !au.c || !cm) return;
    const now = au.c.currentTime, hor = now + 0.12, evs = cm.events, g = gen;
    while (cur < evs.length) {
      const ev = evs[cur], wh = stT + ev.t;
      if (wh > hor) break;
      cur++;
      if (wh < now - 0.04) continue;
      const tp = Math.max(now + 0.002, wh);
      au.hit(ev.v, ev.vel * ev.gm, ev.hz, ev.e - ev.t, tp, pvc, false, cm.mA);
      setTimeout(() => {
        if (!play || g !== gen) return;
        flash(ev.v, ev.hz);
        if (!au.dm && (ev.v === "bell" || ev.v.startsWith("pvc_") || ev.v === "crash" || (ev.v === "kick" && ev.vel > 0.8))) {
          const x = ev.v === "bell" ? 20 + ((ev.hz || 466) - 380) / 500 * 62 : ev.v.startsWith("pvc_") ? 15 + (parseInt(ev.v.slice(4), 10) - 1) * 14 : 50 + (rng(ev.id, 3, 1) - 0.5) * 40;
          const y = ev.v === "bell" ? 28 + rng(ev.id, 5, 2) * 18 : ev.v.startsWith("pvc_") ? 62 + rng(ev.id, 7, 2) * 18 : 50;
          rip(clamp(x, 10, 90), clamp(y, 16, 84), true);
        }
      }, Math.max(0, (tp - now) * 1000));
    }
  };
  const tick = (now) => {
    const lt = stepLive(now);
    if (play && au.c && cm) {
      pos = au.c.currentTime - stT;
      if (pos >= cm.dur + 0.28) { stop(true); return; }
      drawProg(Math.min(pos, cm.dur));
      const ci = clamp(Math.floor(pos / cm.step), 0, cm.curve.length - 1);
      drawTh(Math.min(HD, cm.curve[ci] + lt));
      raf = requestAnimationFrame(tick);
    } else if (lt > 0.0005 || lP > 0.005) {
      drawTh(Math.min(HD, lt));
      raf = requestAnimationFrame(tick);
    } else { drawTh(0); raf = null; }
  };
  const goRaf = () => { if (!raf) raf = requestAnimationFrame(tick); };
  const setUi = (on) => {
    sim.classList.toggle("is-play", on);
    pl.textContent = on ? "Stop" : "Play";
    pb.setAttribute("aria-label", on ? "Stop" : "Play");
    ip.style.display = on ? "none" : "block";
    is.style.display = on ? "block" : "none";
    ph.textContent = on ? "Hold anywhere on glass to mute" : "Tap glass to play · Hold while playing to mute";
  };
  const start = (from) => {
    const c = au.up();
    if (!c) { err("Web Audio is not supported in this browser."); return; }
    err(""); au.reset();
    pos = clamp(from || 0, 0, cm.dur - 0.02);
    stT = c.currentTime - pos + 0.02;
    cur = 0;
    while (cur < cm.events.length && cm.events[cur].t < pos - 0.005) cur++;
    play = true; gen++; setUi(true); sched();
    clearInterval(tm); tm = setInterval(sched, 25); goRaf();
  };
  const stop = (rst) => {
    play = false; gen++; clearInterval(tm); tm = null; au.reset(); setUi(false);
    if (rst) { pos = 0; drawProg(0); }
    goRaf();
  };
  const pick = (k) => {
    const w = play; if (w) stop(true); else pos = 0;
    sc = k === "c" && cust ? cust : bi[Number(k)] || bi[0];
    pvc = resolvePvc(sc); bSt = 0;
    $$("[data-t]").forEach((b) => { const on = b.dataset.t === String(k); b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
    build(); if (w) start(0);
  };
  const manual = (v, hzO) => {
    const c = au.up(); if (!c) return;
    let hz = hzO || 0;
    if (v === "bell" && !hz) { hz = sc.bm[bSt % sc.bm.length] || 466.16; bSt++; updBell(); }
    au.hit(v, 0.88, hz, v === "bell" ? 0.38 : v.startsWith("pvc_") ? 0.24 : DD[v], c.currentTime + 0.002, pvc, true, cm.mA);
    flash(v, hz);
    lP = Math.min(1, lP + cm.mA * 0.85); lT = performance.now(); goRaf();
  };

  $$("[data-t]").forEach((b) => b.addEventListener("click", () => pick(b.dataset.t)));
  const fi = $("[data-f]");
  $('[data-a="ld"]').addEventListener("click", () => fi.click());
  const loadFile = (f) => {
    if (!f) return;
    f.text().then((tx) => {
      cust = normUser(JSON.parse(tx), f.name);
      cb.textContent = cust.label; cb.title = cust.title; cb.classList.add("has");
      err(""); pick("c");
    }).catch((e) => err("Could not load JSON score: " + (e && e.message ? e.message : "invalid file")));
  };
  fi.addEventListener("change", () => { loadFile(fi.files[0]); fi.value = ""; });
  sim.addEventListener("dragover", (e) => { e.preventDefault(); sim.classList.add("is-drag"); });
  sim.addEventListener("dragleave", () => sim.classList.remove("is-drag"));
  sim.addEventListener("drop", (e) => { e.preventDefault(); sim.classList.remove("is-drag"); if (e.dataTransfer && e.dataTransfer.files[0]) loadFile(e.dataTransfer.files[0]); });

  pb.addEventListener("click", () => (play ? stop(true) : start(0)));
  const cib = $('[data-a="ci"]');
  cib.addEventListener("click", () => {
    const w = play; if (w) stop(true);
    withCi = !withCi; cib.setAttribute("aria-pressed", withCi ? "true" : "false");
    pos = 0; build(); if (w) start(0);
  });

  let scr = false;
  const seekX = (cx) => {
    const r = bh.getBoundingClientRect(), t = clamp((cx - r.left) / Math.max(1, r.width), 0, 1) * cm.dur;
    pos = t; drawProg(t); if (play) start(t);
  };
  bh.addEventListener("pointerdown", (e) => { scr = true; try { bh.setPointerCapture(e.pointerId); } catch (_) {} seekX(e.clientX); });
  bh.addEventListener("pointermove", (e) => { if (scr) seekX(e.clientX); });
  bh.addEventListener("pointerup", () => { scr = false; });
  bh.addEventListener("pointercancel", () => { scr = false; });
  bh.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault(); pos = clamp(pos + (e.key === "ArrowRight" ? 2 : -2), 0, cm.dur); drawProg(pos); if (play) start(pos);
    }
  });

  $$("[data-sb]").forEach((b) => b.addEventListener("click", () => {
    st.dataset.s = b.dataset.sb;
    $$("[data-sb]").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
    au.setSurf(b.dataset.sb, 0);
  }));
  $$("[data-eb]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-eb]").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
    au.setEq(b.dataset.eb, 0);
  }));

  const posFg = (x, y) => {
    f1.style.left = clamp(x - 3.2, 12, 82) + "%"; f1.style.top = clamp(y + 2, 22, 80) + "%";
    f2.style.left = clamp(x + 3.2, 18, 88) + "%"; f2.style.top = clamp(y - 3, 20, 78) + "%";
  };
  const dampOn = (x, y) => { posFg(x, y); pd.classList.add("dm"); au.setDamp(true); };
  const dampOff = () => { pdDn = false; clearTimeout(pdTm); pdTm = null; pd.classList.remove("dm"); au.setDamp(false); };
  pd.addEventListener("pointerdown", (e) => {
    e.preventDefault(); au.up(); pdDn = true;
    try { pd.setPointerCapture(e.pointerId); } catch (_) {}
    const r = pd.getBoundingClientRect(), x = clamp((e.clientX - r.left) / Math.max(1, r.width), 0, 1), y = clamp((e.clientY - r.top) / Math.max(1, r.height), 0, 1);
    rip(x * 100, y * 100, false);
    if (play) dampOn(x * 100, y * 100);
    else {
      if (y < 0.5) manual("bell", sc.bs[Math.min(sc.bs.length - 1, Math.floor(x * sc.bs.length))]);
      else { const i = Math.min(5, Math.floor(x * 6)); manual("pvc_" + (i + 1), pvc[i]); }
      clearTimeout(pdTm); pdTm = setTimeout(() => { if (pdDn) dampOn(x * 100, y * 100); }, 165);
    }
  });
  pd.addEventListener("pointermove", (e) => {
    if (!pdDn || !pd.classList.contains("dm")) return;
    const r = pd.getBoundingClientRect();
    posFg(clamp((e.clientX - r.left) / Math.max(1, r.width), 0, 1) * 100, clamp((e.clientY - r.top) / Math.max(1, r.height), 0, 1) * 100);
  });
  ["pointerup","pointerleave","pointercancel","lostpointercapture"].forEach((ev) => pd.addEventListener(ev, dampOff));
  pd.addEventListener("keydown", (e) => { if (!e.repeat && e.key === "Enter") { e.preventDefault(); if (play) dampOn(50, 52); else { rip(50, 35, false); manual("bell"); } } });
  pd.addEventListener("keyup", (e) => { if (e.key === "Enter") dampOff(); });

  $$("[data-v]").forEach((b) => {
    b.addEventListener("pointerdown", (e) => { if (e.button === 0 || e.pointerType !== "mouse") { e.preventDefault(); manual(b.dataset.v); } });
    b.addEventListener("keydown", (e) => { if (!e.repeat && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); manual(b.dataset.v); } });
  });

  const KM = { "1":"pvc_1","2":"pvc_2","3":"pvc_3","4":"pvc_4","5":"pvc_5","6":"pvc_6",b:"bell",k:"kick",s:"snare",r:"rimshot",h:"hat_closed",t:"tom_mid",c:"cowbell",x:"crash" };
  document.addEventListener("keydown", (e) => {
    if (e.repeat || e.metaKey || e.ctrlKey || e.altKey) return;
    const tg = e.target && e.target.tagName;
    if (tg === "INPUT" || tg === "TEXTAREA" || tg === "SELECT" || (e.target && e.target.isContentEditable)) return;
    const k = e.key.toLowerCase();
    if (KM[k]) manual(KM[k]);
    else if (e.key === " ") {
      const ins = rt.contains(document.activeElement), sa = document.body && document.body.dataset.tdsStandalone === "1";
      if ((ins && tg !== "BUTTON") || sa || play) { e.preventDefault(); if (play) stop(true); else start(0); }
    }
  });

  const cpb = $('[data-a="cp"]'), cmd = $("[data-cm]").textContent;
  let cpTm = null;
  const ok = () => { cpb.textContent = "Copied!"; cpb.classList.add("ok"); clearTimeout(cpTm); cpTm = setTimeout(() => { cpb.textContent = "Copy"; cpb.classList.remove("ok"); }, 1800); };
  const fb = () => { const a = document.createElement("textarea"); a.value = cmd; a.setAttribute("readonly",""); a.style.cssText = "position:fixed;opacity:0"; document.body.appendChild(a); a.select(); try { document.execCommand("copy"); ok(); } catch (_) {} a.remove(); };
  cpb.addEventListener("click", () => (navigator.clipboard && navigator.clipboard.writeText ? navigator.clipboard.writeText(cmd).then(ok).catch(fb) : fb()));
  build();
}

function boot() { document.querySelectorAll("[data-tds]").forEach(init); }
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();"""


def _build_widget_js(bundle: dict[str, Any]) -> str:
    return _min_js(WIDGET_JS_TEMPLATE).replace("__DATA_JSON__", _js_json(bundle))


def render_demo_html(widget_css: str, widget_js: str) -> str:
    favicon = (
        "data:image/svg+xml,"
        "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
        "%3Crect width='32' height='32' rx='8' fill='%23141413'/%3E"
        "%3Crect x='5' y='8' width='22' height='16' rx='4' fill='%23f0eee6'/%3E"
        "%3Ccircle cx='16' cy='16' r='3.2' fill='%23c25a38'/%3E%3C/svg%3E"
    )
    shell_css = _min_css("""
      :root{--bone:#f0eee6;--ink:#141413;--ink-soft:#3d3a34;--ink-faint:#615c52;--ink-line:#dad6c9;--clay:#c25a38;
        --sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
        --display:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Times New Roman",serif;
        --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;}
      *{box-sizing:border-box}
      body{margin:0;background:var(--bone);color:var(--ink);font-family:var(--sans);font-weight:300;line-height:1.65;-webkit-font-smoothing:antialiased}
      .wrap{max-width:44rem;margin:0 auto;padding:3.25rem 1.35rem 4.5rem}
      .eyebrow{font-family:var(--mono);font-size:.74rem;letter-spacing:.11em;text-transform:uppercase;color:var(--ink-faint);margin-bottom:.75rem}
      h1{font-family:var(--display);font-weight:700;font-size:2.1rem;line-height:1.16;margin:0 0 .7rem}
      .lede{font-size:1.06rem;color:var(--ink-soft);margin:0 0 .9rem}
      .nav-links{display:flex;flex-wrap:wrap;gap:.5rem 1.2rem;font-size:.9rem;margin-bottom:.5rem}
      a{color:var(--clay);text-decoration-thickness:1px;text-underline-offset:2px}
      .keys-note{font-family:var(--mono);font-size:.73rem;color:var(--ink-faint);margin:.9rem 0 0}
      footer{margin-top:3rem;padding-top:1.5rem;border-top:1px solid var(--ink-line);font-size:.86rem;color:var(--ink-faint);display:flex;flex-wrap:wrap;justify-content:space-between;gap:.6rem}
      @media(max-width:600px){.wrap{padding:2.1rem 1rem 3.2rem}h1{font-size:1.65rem}}
    """)
    markup = _widget_markup(include_intro=False)
    return f"""<!doctype html>
<!-- Generated by tools/build_web_demo.py. Do not edit by hand; re-run to rebuild. -->
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<link rel="icon" type="image/svg+xml" href="{favicon}" />
<title>Magic Trackpad Drum &amp; Bell Simulator · trackpad-drum-solo</title>
<meta name="description" content="Zero-backend Web Audio preview of trackpad-drum-solo: 19-voice Force Touch synthesis, bare-wood vs. folded-towel switch, and hold-to-mute glass." />
<style>{shell_css}{widget_css}</style>
</head>
<body data-tds-standalone="1">
<main class="wrap">
<div class="eyebrow">Interactive Preview · trackpad-drum-solo</div>
<h1>Magic Trackpad Drum &amp; Bell Simulator</h1>
<p class="lede">Hear the 19-voice Force Touch glass synth right in your browser, flip between bare wood and a folded towel, and press the glass while playing to mute it with your fingers.</p>
<div class="nav-links">
<a href="https://nicklosier.com/trackpad-drum-solo/">Read the 3-minute write-up</a>
<a href="https://github.com/n0012/trackpad-drum-solo" target="_blank" rel="noopener noreferrer">View on GitHub</a>
</div>
{markup}
<p class="keys-note">Keys: 1-6 PVC pipes · B bell motif · K S R H T C X drums · Space play/stop · Drop any score .json onto the player.</p>
<footer>
<a href="https://nicklosier.com/trackpad-drum-solo/">nicklosier.com/trackpad-drum-solo</a>
<span>MIT Licensed · Public-domain &amp; original tracks bundled · Views are my own and do not represent any employer.</span>
</footer>
</main>
<script>{widget_js}</script>
</body>
</html>
"""


def render_blog_html(existing: str, widget_css: str, widget_js: str) -> str:
    updated = existing.replace("Sunday night I saw", "A couple weeks ago I saw")
    markup = _widget_markup(include_intro=True)
    block = (
        f"      {BEGIN_MARKER}\n"
        f"      <style>{widget_css}</style>\n"
        f"{markup}\n"
        f"      <script>{widget_js}</script>\n"
        f"      {END_MARKER}"
    )
    marker_re = re.compile(rf"[ \t]*{re.escape(BEGIN_MARKER)}.*?{re.escape(END_MARKER)}", re.DOTALL)
    if marker_re.search(updated):
        return marker_re.sub(lambda _: block, updated, count=1)

    slot_re = re.compile(r'(<div class="insert-slot">.*?Single-take video.*?</div>)', re.DOTALL)
    match = slot_re.search(updated)
    if not match:
        raise RuntimeError(
            "Could not find BEGIN/END INTERACTIVE DEMO markers or the [INSERT: Video Embed] slot in docs/nicklosier-blog.html."
        )
    return updated[: match.end()] + "\n\n" + block + updated[match.end() :]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build docs/demo.html and inject widget into docs/nicklosier-blog.html.")
    parser.add_argument("--check", action="store_true", help="Verify generated outputs are up to date without writing.")
    args = parser.parse_args(argv)

    bundle = _load_bundle()
    widget_css = _min_css(WIDGET_CSS)
    widget_js = _build_widget_js(bundle)
    expected_demo = render_demo_html(widget_css, widget_js)
    if not BLOG_HTML.is_file():
        print(f"ERROR: missing {BLOG_HTML}", file=sys.stderr)
        return 2
    expected_blog = render_blog_html(BLOG_HTML.read_text(encoding="utf-8"), widget_css, widget_js)

    targets = ((DEMO_HTML, expected_demo), (BLOG_HTML, expected_blog))
    if args.check:
        stale = [
            str(p.relative_to(REPO_ROOT))
            for p, exp in targets
            if not p.is_file() or p.read_text(encoding="utf-8") != exp
        ]
        if stale:
            print("STALE: " + ", ".join(stale) + " (run python3 tools/build_web_demo.py)", file=sys.stderr)
            return 1
        print("OK: docs/demo.html and docs/nicklosier-blog.html are up to date.")
        return 0

    for path, content in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"Wrote {path.relative_to(REPO_ROOT)} ({len(content.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
