#!/usr/bin/env python3
"""Build the zero-backend, self-contained Web Audio Magic Trackpad simulator.

Deterministic, stdlib-only Python 3.11+ generator that:
  1. Reads the four allow-listed public-domain/original preset JSONs plus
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
import math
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
    ("we-wish-you-a-merry-christmas", "We Wish You"),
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
    "we-wish-you-a-merry-christmas": [392, 523.25, 523.25, 587.33, 523.25, 493.88, 440, 440, 587.33, 587.33, 659.25, 587.33, 523.25, 493.88],
    "blue-man-glass": [587.33, 698.46, 783.99, 880, 1046.5, 1174.66],
}
BELL_SCALES: dict[str, list[float]] = {
    "carol-of-the-bells": [392, 440, 466.16, 523.25, 587.33, 622.25, 698.46, 783.99],
    "jingle-bells": [523.25, 587.33, 659.25, 698.46, 783.99, 880, 987.77, 1046.5],
    "we-wish-you-a-merry-christmas": [392, 440, 493.88, 523.25, 587.33, 659.25, 698.46, 783.99],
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


_WOOD_SVG = (
    "data:image/svg+xml,"
    "%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20width='240'%20height='120'%20viewBox='0%200%20240%20120'%3E"
    "%3Cg%20fill='none'%20stroke-width='1.1'%3E"
    "%3Cpath%20d='M0%209Q60%205%20120%2010T240%209M0%2021Q80%2025%20150%2019T240%2021M0%2036Q50%2032%20120%2037T240%2035M0%2051Q90%2047%20165%2052T240%2050M0%2069Q65%2073%20130%2067T240%2070M0%2084Q75%2080%20145%2086T240%2083M0%2098Q55%20102%20125%2097T240%2099M0%20112Q85%20109%20160%20113T240%20111'%20stroke='rgba(28,12,4,0.22)'/%3E"
    "%3Cpath%20d='M0%2015Q70%2018%20140%2014T240%2015M0%2029Q60%2026%20130%2030T240%2028M0%2044Q80%2048%20155%2042T240%2044M0%2063Q50%2060%20120%2064T240%2062M0%2077Q85%2074%20160%2078T240%2076M0%2092Q65%2095%20135%2090T240%2092M0%20106Q75%20103%20150%20107T240%20105'%20stroke='rgba(255,220,172,0.11)'/%3E"
    "%3C/g%3E%3C/svg%3E"
)

_PINE_SPRIG = (
    '<svg class="tds-sp{cls}" viewBox="0 0 48 22" width="42" height="19" aria-hidden="true">'
    '<path d="M4 13Q20 10 39 12" fill="none" stroke="#5b3d25" stroke-width="1.3" stroke-linecap="round"/>'
    '<g fill="none" stroke-linecap="round">'
    '<path d="M12 12L4 5M18 11L9 3M25 11L18 2M32 11L27 3M14 13L5 19M21 12L13 20M28 12L23 20" stroke="#3c8260" stroke-width="1.45"/>'
    '<path d="M9 12L2 9M21 11L14 5M29 11L24 5M35 11L32 5M18 12L10 17M25 12L19 18" stroke="#60a884" stroke-width="1.15"/>'
    '<path d="M15 11L11 4M31 12L29 19" stroke="#d9a94e" stroke-width=".85" opacity=".75"/>'
    "</g>"
    '<circle cx="40.5" cy="9.4" r="2.35" fill="#c2292f"/>'
    '<circle cx="43.8" cy="12.2" r="2.3" fill="#a82026"/>'
    '<circle cx="39.8" cy="14.1" r="2.2" fill="#d03339"/>'
    '<circle cx="39.8" cy="8.7" r=".65" fill="#f9d0d1"/>'
    '<circle cx="43.1" cy="11.5" r=".6" fill="#f9d0d1"/>'
    '<circle cx="39.1" cy="13.4" r=".6" fill="#f9d0d1"/>'
    "</svg>"
)


def _fairy_lights_svg() -> str:
    """Build draped inline SVG Christmas fairy lights with soft radial glows flush on the cord."""
    def qbez(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], t: float) -> tuple[float, float, float]:
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        dx = 2 * mt * (p1[0] - p0[0]) + 2 * t * (p2[0] - p1[0])
        dy = 2 * mt * (p1[1] - p0[1]) + 2 * t * (p2[1] - p1[1])
        return x, y, math.degrees(math.atan2(dy, dx))

    # Evenly spaced across x so bulbs never bunch at the center peak on desktop or mobile.
    palette = (
        ("#ffbf52", "#ffbe4d"),
        ("#e8494f", "#e8494f"),
        ("#fff2cf", "#ffe9b3"),
        ("#f2c864", "#f0c254"),
    )
    defs = "".join(
        f'<radialGradient id="tdsg{i}" cx="50%" cy="50%" r="50%">'
        f'<stop offset="0%" stop-color="{gc}" stop-opacity=".68"/>'
        f'<stop offset="38%" stop-color="{gc}" stop-opacity=".22"/>'
        f'<stop offset="100%" stop-color="{gc}" stop-opacity="0"/>'
        "</radialGradient>"
        for i, (_, gc) in enumerate(palette)
    )
    bulbs: list[str] = []
    for i in range(15):
        x_target = 30.0 + i * (640.0 / 14.0)
        if x_target <= 350.0:
            t = x_target / 350.0
            x, y, ang = qbez((0, 7), (175, 29), (350, 10), t)
        else:
            t = (x_target - 350.0) / 350.0
            x, y, ang = qbez((350, 10), (525, 29), (700, 7), t)
        ci = i % len(palette)
        col = palette[ci][0]
        delay = -round((i * 0.53) % 3.4, 2)
        dur = round(2.7 + (i % 4) * 0.45, 2)
        rot = round(ang * 0.42, 1)
        bulbs.append(
            f'<g class="tds-b" style="--d:{delay}s;--u:{dur}s" transform="translate({x:.1f},{y:.1f}) rotate({rot})">'
            f'<circle class="tds-bg" cy="7.5" r="16" fill="url(#tdsg{ci})"/>'
            f'<rect x="-1.6" y="-.7" width="3.2" height="3.8" rx=".8" fill="#2c4438"/>'
            f'<ellipse cy="7.2" rx="2.55" ry="4.15" fill="{col}"/>'
            f'<ellipse cx="-.75" cy="5.7" rx=".65" ry="1.25" fill="#fffdf7" opacity=".82"/>'
            "</g>"
        )
    return (
        '<svg class="tds-lt" data-lt viewBox="0 0 700 48" preserveAspectRatio="xMidYMin slice" aria-hidden="true">'
        f"<defs>{defs}</defs>"
        '<path d="M0 7Q175 29 350 10Q525 29 700 7" fill="none" stroke="#091710" stroke-width="2.1"/>'
        '<path d="M0 6.5Q175 28.5 350 9.5Q525 28.5 700 6.5" fill="none" stroke="#2f5946" stroke-width=".8" opacity=".85"/>'
        + "".join(bulbs)
        + "</svg>"
    )


WIDGET_CSS = f"""
.tds-w{{
  --p0:#0d2119;--p1:#132e24;--p2:#1b3f32;
  --cr:#faf6ee;--sf:#efe9dc;--i:#14211b;--is:#37423c;--if:#59615b;--l:#d8d0bf;
  --rd:#a82428;--rdh:#8e1c20;--gd:#d9a94e;--gdh:#f3d285;--gn:#2b7549;--am:#c2831a;
  --fn:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;
  --dp:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Times New Roman",serif;
  --fm:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  margin:1.75rem 0 2rem;font-family:var(--fn);color:var(--i);line-height:1.45;text-align:left;
}}
.tds-w *,.tds-w *::before,.tds-w *::after{{box-sizing:border-box}}
.tds-w button{{appearance:none;cursor:pointer;font-family:var(--fn)}}
.tds-note{{margin:0 0 .9rem;font-size:.98rem;color:#3d3a34;line-height:1.65}}
.tds-sim{{
  background:var(--p1);border:1px solid rgba(217,169,78,.45);border-radius:20px;overflow:hidden;
  box-shadow:0 2px 4px rgba(8,18,14,.14),0 22px 46px -24px rgba(8,18,14,.52),inset 0 1px 0 rgba(245,215,142,.22);
  transition:border-color .15s,box-shadow .15s;
}}
.tds-sim.is-drag{{border-color:var(--gdh);box-shadow:0 0 0 3px rgba(217,169,78,.32),0 20px 44px -22px rgba(8,18,14,.5)}}
/* Evergreen holiday header + fairy lights + gentle snow */
.tds-hdr{{
  position:relative;padding:2.2rem 1.2rem .85rem;text-align:center;
  background:
    radial-gradient(ellipse 72% 85% at 50% 0%,rgba(243,210,133,.18),transparent 66%),
    linear-gradient(180deg,var(--p0),var(--p1) 58%,var(--p2));
  border-bottom:1px solid rgba(217,169,78,.32);overflow:hidden;
}}
.tds-hdr::before,.tds-hdr::after{{
  content:"";position:absolute;inset:-40px 0 0;pointer-events:none;
  background-repeat:repeat;
}}
.tds-hdr::before{{
  background-image:
    radial-gradient(1.7px 1.7px at 28px 18px,rgba(255,250,240,.52),transparent 72%),
    radial-gradient(1.4px 1.4px at 112px 44px,rgba(255,248,232,.4),transparent 72%),
    radial-gradient(1.9px 1.9px at 196px 26px,rgba(255,250,240,.46),transparent 72%),
    radial-gradient(1.3px 1.3px at 66px 76px,rgba(255,248,232,.36),transparent 72%),
    radial-gradient(1.6px 1.6px at 158px 88px,rgba(255,250,240,.44),transparent 72%);
  background-size:220px 110px;animation:tds-sn 14s linear infinite;
}}
.tds-hdr::after{{
  background-image:
    radial-gradient(2.4px 2.4px at 54px 32px,rgba(255,249,235,.36),transparent 72%),
    radial-gradient(2.1px 2.1px at 172px 62px,rgba(255,249,235,.3),transparent 72%),
    radial-gradient(1.6px 1.6px at 128px 14px,rgba(243,210,133,.34),transparent 72%);
  background-size:240px 120px;animation:tds-sn 21s linear infinite;
}}
@keyframes tds-sn{{0%{{transform:translateY(0)}}100%{{transform:translateY(110px)}}}}
.tds-lt{{
  position:absolute;top:0;left:0;width:100%;height:48px;pointer-events:none;z-index:2;
  transition:opacity .12s,filter .12s;
}}
.tds-b{{transform-box:view-box}}
.tds-bg{{animation:tds-tw var(--u,3s) ease-in-out var(--d,0s) infinite;transition:opacity .08s}}
@keyframes tds-tw{{0%,100%{{opacity:.58}}50%{{opacity:1}}}}
.tds-lt.pls .tds-bg{{opacity:1!important}}
.tds-lt.pls{{filter:brightness(1.18) drop-shadow(0 0 4px rgba(255,208,112,.45))}}
.tds-lt.bgl{{filter:brightness(1.26) drop-shadow(0 0 6px rgba(245,215,142,.65))}}
.tds-lt.dm{{opacity:.38;filter:saturate(.65) brightness(.78)}}
.tds-ttl-r{{position:relative;z-index:3;display:inline-flex;align-items:center;justify-content:center;gap:.55rem;margin:0 0 .45rem}}
.tds-ttl{{font:700 1.28rem/1.15 var(--dp);color:#fbf6eb;letter-spacing:-.01em;margin:0;text-shadow:0 1px 10px rgba(0,0,0,.35)}}
.tds-sp{{flex:0 0 auto;display:block;filter:drop-shadow(0 1px 2px rgba(0,0,0,.35))}}
.tds-sp.r{{transform:scaleX(-1)}}
.tds-sub{{position:relative;z-index:3;display:flex;flex-direction:column;align-items:center;gap:.3rem;margin-bottom:.8rem}}
.tds-badge{{
  display:inline-flex;align-items:center;justify-content:center;gap:.42rem;font:400 .68rem/1.35 var(--fm);
  letter-spacing:.025em;color:#f3e5c4;background:rgba(7,19,14,.58);text-align:center;
  border:1px solid rgba(217,169,78,.34);border-radius:999px;padding:.24rem .7rem;
}}
.tds-dot{{width:7px;height:7px;border-radius:50%;background:#c9a65e;flex:0 0 auto;transition:.15s}}
.tds-sim.is-play .tds-dot{{background:#e8494f;box-shadow:0 0 0 3px rgba(232,73,79,.32)}}
.tds-ios{{display:none;font:400 .66rem var(--fm);color:rgba(243,229,196,.78)}}
.tds-tracks{{position:relative;z-index:3;display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:.38rem}}
.tds-pill{{
  font-size:.81rem;font-weight:500;color:#ebe2ce;background:rgba(255,250,238,.07);
  border:1px solid rgba(217,169,78,.28);border-radius:999px;padding:.34rem .78rem;
  white-space:nowrap;transition:.14s;
}}
.tds-pill:hover{{border-color:rgba(243,210,133,.62);background:rgba(255,250,238,.14);color:#fff}}
.tds-pill.on{{background:var(--cr);border-color:var(--gdh);color:var(--p0);font-weight:600;box-shadow:0 2px 10px -3px rgba(0,0,0,.4)}}
.tds-pill.on:hover{{background:#fff}}
.tds-load{{border-style:dashed;font-family:var(--fm)!important;font-size:.71rem;padding:.34rem .68rem;color:#e4d3ad;border-color:rgba(217,169,78,.42)}}
.tds-load:hover{{border-color:var(--gdh);color:#fff6de}}
.tds-cust{{display:none}}
.tds-cust.has{{display:inline-flex;max-width:12rem;overflow:hidden;text-overflow:ellipsis}}
/* 3-surface desk stage */
.tds-st{{
  position:relative;padding:1.85rem 1.25rem 1.35rem;overflow:hidden;
  border-bottom:1px solid rgba(217,169,78,.3);transition:background .3s;
}}
.tds-st[data-s="wood"],.tds-st[data-s="towel"]{{
  background:
    radial-gradient(ellipse 68% 78% at 50% 44%,rgba(255,222,154,.24),rgba(255,196,108,.05) 54%,rgba(14,6,2,.48)),
    repeating-linear-gradient(180deg,transparent 0 58px,rgba(26,11,4,.34) 58px 59.5px,rgba(255,220,175,.07) 59.5px 60.5px),
    url("{_WOOD_SVG}"),
    linear-gradient(180deg,#70482b,#825636 32%,#6b4327 68%,#59361e);
  background-size:auto,auto,240px 120px,auto;
}}
.tds-st[data-s="air"]{{
  background:
    radial-gradient(circle 48px at 16% 28%,rgba(245,205,118,.2),transparent 70%),
    radial-gradient(circle 60px at 84% 24%,rgba(232,96,92,.14),transparent 70%),
    radial-gradient(circle 44px at 80% 78%,rgba(245,205,118,.16),transparent 70%),
    radial-gradient(circle 54px at 20% 76%,rgba(126,196,158,.14),transparent 70%),
    radial-gradient(ellipse 74% 68% at 50% 62%,#204a3a,#132e24 58%,#0b1d16);
}}
.tds-st::after{{
  content:"";position:absolute;inset:0;pointer-events:none;
  box-shadow:inset 0 10px 18px -12px rgba(0,0,0,.55),inset 0 -10px 16px -12px rgba(0,0,0,.45);
}}
/* Plush cranberry & cream tartan folded holiday kitchen towel */
.tds-twl{{
  position:absolute;top:10px;bottom:10px;left:50%;width:min(94%,446px);
  transform:translateX(-50%) scale(.96);border-radius:16px;opacity:0;pointer-events:none;
  background:
    repeating-linear-gradient(45deg,rgba(255,248,236,.06) 0 1.5px,transparent 1.5px 3.5px),
    repeating-linear-gradient(-45deg,rgba(18,4,6,.07) 0 1.5px,transparent 1.5px 3.5px),
    repeating-linear-gradient(90deg,transparent 0 42px,rgba(244,234,214,.32) 42px 46px,transparent 46px 50px,rgba(217,169,78,.28) 50px 52px,transparent 52px 74px,rgba(18,48,36,.42) 74px 86px),
    repeating-linear-gradient(0deg,transparent 0 42px,rgba(244,234,214,.32) 42px 46px,transparent 46px 50px,rgba(217,169,78,.28) 50px 52px,transparent 52px 74px,rgba(18,48,36,.42) 74px 86px),
    linear-gradient(160deg,#9b2228,#7d191e 55%,#671317);
  box-shadow:
    inset 0 2px 6px rgba(255,242,226,.22),
    inset 0 -6px 14px rgba(24,4,6,.45),
    inset 0 0 0 7px rgba(244,234,214,.09),
    0 10px 22px -6px rgba(10,4,2,.58),
    0 2px 5px rgba(10,4,2,.38);
  transition:opacity .26s,transform .28s cubic-bezier(.22,1,.36,1);
}}
.tds-twl::before{{
  content:"";position:absolute;inset:7px;border-radius:11px;
  border:1px dashed rgba(244,234,214,.28);pointer-events:none;
}}
.tds-st[data-s="towel"] .tds-twl{{opacity:1;transform:translateX(-50%) scale(1)}}
/* Real Apple Magic Trackpad (White Multi-Touch Glass, USB-C, 160x114.9mm) */
.tds-hw{{
  position:relative;z-index:2;width:min(100%,332px);margin:0 auto;
  transition:transform .28s cubic-bezier(.22,1,.36,1);
}}
.tds-st[data-s="air"] .tds-hw{{transform:translateY(-10px) scale(1.015)}}
.tds-hw.vb{{animation:tds-vb 68ms linear}}
@keyframes tds-vb{{0%,100%{{transform:translate(0,0)}}25%{{transform:translate(.6px,-.4px)}}55%{{transform:translate(-.6px,.5px)}}80%{{transform:translate(.4px,.3px)}}}}
.tds-shd{{
  position:absolute;inset:3px 2px -4px;border-radius:19px;pointer-events:none;
  background:rgba(12,6,2,.56);filter:blur(7px);
  box-shadow:0 3px 6px rgba(12,6,2,.55);
  transition:transform .28s,filter .28s,opacity .28s,inset .28s;
}}
.tds-st[data-s="towel"] .tds-shd{{inset:4px 3px -5px;background:rgba(20,4,6,.5);filter:blur(10px);box-shadow:0 4px 10px rgba(20,4,6,.4)}}
.tds-st[data-s="air"] .tds-shd{{inset:16px -6px -14px;background:rgba(2,8,5,.78);filter:blur(18px);transform:translateY(22px) scale(.96);opacity:.95}}
/* Braided white Apple USB-C cable + strain-relief boot */
.tds-cb{{
  position:absolute;left:50%;bottom:calc(100% - 1px);transform:translateX(-50%);
  width:20px;height:66px;pointer-events:none;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
}}
.tds-cw{{
  width:5.5px;height:48px;
  background:
    repeating-linear-gradient(45deg,rgba(120,126,136,.24) 0 1px,transparent 1px 2.8px),
    repeating-linear-gradient(-45deg,rgba(120,126,136,.2) 0 1px,transparent 1px 2.8px),
    linear-gradient(90deg,#cfd3d9,#f6f7f9 36%,#fff 52%,#e2e5ea 76%,#c3c8cf);
  box-shadow:1px 0 3px rgba(0,0,0,.35);
  -webkit-mask-image:linear-gradient(to top,#000 58%,transparent);
  mask-image:linear-gradient(to top,#000 58%,transparent);
}}
.tds-btp{{
  width:11px;height:7px;border-radius:2.5px 2.5px 0 0;margin-top:-1px;
  background:linear-gradient(90deg,#d2d6dc,#f6f7f9 34%,#fff 52%,#e1e4e9 76%,#c5cad1);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.9),0 1px 2px rgba(0,0,0,.25);
}}
.tds-plg{{
  width:15px;height:11px;border-radius:2.5px 2.5px 1px 1px;
  background:linear-gradient(90deg,#d5d9df,#f7f8fa 32%,#fff 50%,#e3e6eb 74%,#c7ccd3);
  border-bottom:1.5px solid #2b3036;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.95),0 2px 3px rgba(0,0,0,.32);
}}
/* Tiny recessed power switch on top-right aluminum rim */
.tds-pwr{{
  position:absolute;top:-1.5px;right:26px;width:15px;height:3.2px;border-radius:1.6px;
  background:#2a2f36;box-shadow:0 1px 0 rgba(255,255,255,.65);pointer-events:none;z-index:4;
  display:flex;align-items:center;justify-content:space-between;padding:0 1.2px;
}}
.tds-pwr::before{{content:"";width:4px;height:1.8px;border-radius:1px;background:#4ac26b}}
.tds-pwr::after{{content:"";width:7px;height:2.2px;border-radius:1px;background:linear-gradient(180deg,#f5f7f9,#bcc2cb)}}
/* Machined silver anodized aluminum chamfered frame */
.tds-fr{{
  position:relative;width:100%;aspect-ratio:160/115;padding:3.5px;border-radius:17px;
  background:linear-gradient(142deg,#f8f9fb,#d9dde3 26%,#9fa6b0 54%,#d2d7de 78%,#eef0f3);
  box-shadow:
    inset 0 1px .5px rgba(255,255,255,.98),
    inset 0 -1.5px 1px rgba(62,68,78,.5),
    inset 1px 0 .5px rgba(255,255,255,.72),
    inset -1px 0 .5px rgba(102,109,120,.38),
    0 1px 1px rgba(0,0,0,.22);
}}
/* Fine dark glass-to-aluminum gasket seam */
.tds-gk{{
  width:100%;height:100%;border-radius:14px;padding:1px;
  background:rgba(30,36,44,.22);box-shadow:0 .5px 0 rgba(255,255,255,.82);
}}
/* Satin frosted white Multi-Touch glass face */
.tds-pad{{
  position:relative;width:100%;height:100%;border-radius:13px;overflow:hidden;
  background:linear-gradient(155deg,#fbfcfd,#f1f3f6 52%,#e8ebef);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.96),inset 0 -1.5px 3px rgba(20,24,30,.06),inset 1px 0 2px rgba(255,255,255,.65);
  cursor:pointer;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;
  display:flex;align-items:center;justify-content:center;
  transition:background .12s,box-shadow .12s,transform .07s;
}}
.tds-pad::before{{
  content:"";position:absolute;inset:0;pointer-events:none;z-index:1;
  background:linear-gradient(126deg,rgba(255,255,255,.68),rgba(255,255,255,.2) 26%,transparent 46%);
}}
.tds-pad.dm{{
  background:linear-gradient(155deg,#eceff2,#e2e6eb 55%,#dadfe5);
  box-shadow:inset 0 2px 6px rgba(20,24,30,.12),inset 0 1px 0 rgba(255,255,255,.65);
}}
.tds-ph{{
  position:relative;z-index:2;font-size:.77rem;font-weight:400;letter-spacing:.01em;
  color:rgba(86,93,104,.74);pointer-events:none;transition:opacity .15s,transform .18s;
}}
.tds-sim.is-play .tds-ph{{
  position:absolute;bottom:11px;font:500 .66rem var(--fm);letter-spacing:.03em;
  color:#4e5662;background:rgba(255,255,255,.72);border:1px solid rgba(130,138,150,.28);
  padding:.18rem .58rem;border-radius:999px;
}}
.tds-pad.dm .tds-ph{{opacity:0}}
.tds-rs{{position:absolute;inset:0;pointer-events:none;z-index:2}}
.tds-r{{
  position:absolute;width:20px;height:20px;margin:-10px 0 0 -10px;border-radius:50%;
  border:1.5px solid rgba(74,110,152,.62);animation:tds-r .64s cubic-bezier(.16,.68,.26,1) forwards;
}}
.tds-r.gd{{border-color:rgba(212,155,48,.78);box-shadow:0 0 0 1px rgba(245,215,142,.28)}}
.tds-r.sf{{border-color:rgba(82,116,154,.4);animation-duration:.5s}}
.tds-r.gd.sf{{border-color:rgba(212,155,48,.52)}}
@keyframes tds-r{{0%{{transform:scale(.45);opacity:.72}}100%{{transform:scale(8.5);opacity:0}}}}
.tds-ov{{
  position:absolute;inset:0;z-index:3;display:flex;align-items:center;justify-content:center;
  background:rgba(214,220,228,.34);opacity:0;pointer-events:none;transition:opacity .09s;
}}
.tds-pad.dm .tds-ov{{opacity:1}}
.tds-fg{{
  position:absolute;width:48px;height:68px;margin:-34px 0 0 -24px;border-radius:999px;
  background:radial-gradient(ellipse at 50% 46%,rgba(66,56,52,.28),rgba(74,64,60,.14) 46%,rgba(74,64,60,.03) 72%,transparent 88%);
  filter:blur(2.5px);transform:rotate(-7deg);
}}
.tds-fg.r{{width:46px;height:72px;margin:-36px 0 0 -23px;transform:rotate(-3deg)}}
.tds-dp{{
  position:relative;font:600 .7rem var(--fm);letter-spacing:.05em;
  color:#fbf6eb;background:rgba(15,36,28,.9);border:1px solid rgba(217,169,78,.48);
  padding:.3rem .72rem;border-radius:999px;box-shadow:0 4px 12px rgba(0,0,0,.22);
}}
/* Warm cream lower control deck */
.tds-dk{{background:var(--cr);padding:.86rem 1.15rem .88rem}}
.tds-err{{display:none;margin:0 0 .7rem;padding:.45rem .7rem;border-radius:9px;background:#fae6e6;border:1px solid #dfb0b2;color:#7c1c20;font-size:.8rem}}
.tds-err.on{{display:block}}
.tds-tr{{display:flex;align-items:center;gap:.75rem;margin-bottom:.9rem}}
.tds-play{{
  display:inline-flex;align-items:center;justify-content:center;gap:.4rem;min-width:92px;height:40px;
  padding:0 1rem;border-radius:999px;border:1px solid rgba(255,220,220,.18);
  background:linear-gradient(180deg,#bd2b30,var(--rd));color:#fff;
  font-size:.88rem;font-weight:600;flex:0 0 auto;
  box-shadow:0 2px 8px -2px rgba(168,36,40,.5),inset 0 1px 0 rgba(255,255,255,.2);
  transition:background .14s,transform .08s;
}}
.tds-play:hover{{background:linear-gradient(180deg,#a82328,var(--rdh))}}
.tds-play:active{{transform:scale(.97)}}
.tds-sim.is-play .tds-play{{background:linear-gradient(180deg,var(--p2),var(--p0));border-color:rgba(217,169,78,.45);box-shadow:0 2px 8px -2px rgba(13,33,25,.45)}}
.tds-play svg{{width:13px;height:13px;fill:currentColor;display:block}}
.tds-pc{{flex:1 1 auto;min-width:0}}
.tds-m{{display:flex;justify-content:space-between;align-items:baseline;gap:.5rem;margin-bottom:.3rem}}
.tds-sec{{font-size:.82rem;font-weight:600;color:var(--i);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.tds-tm{{font:400 .72rem var(--fm);font-variant-numeric:tabular-nums;color:var(--if);flex:0 0 auto}}
.tds-bh{{padding:5px 0;cursor:pointer;touch-action:none}}
.tds-bar{{position:relative;height:7px;background:#e4ddd0;border-radius:999px;overflow:hidden}}
.tds-bf{{position:absolute;inset:0 auto 0 0;width:0;background:linear-gradient(90deg,var(--rd),#c9383c);border-radius:999px;pointer-events:none}}
.tds-bt{{position:absolute;inset:0;pointer-events:none}}
.tds-bt i{{position:absolute;top:0;bottom:0;width:1px;background:rgba(250,246,238,.88)}}
.tds-ci{{
  font-family:var(--fm)!important;font-size:.69rem;color:var(--if);background:none;
  border:1px solid var(--l);border-radius:8px;padding:.34rem .55rem;flex:0 0 auto;white-space:nowrap;
}}
.tds-ci:hover{{border-color:#b7ae9c;color:var(--i)}}
.tds-ci[aria-pressed="true"]{{background:#f6e2e2;border-color:#d49496;color:var(--rdh)}}
.tds-ctrls,.tds-cg{{display:flex;align-items:center}}
.tds-ctrls{{flex-wrap:wrap;justify-content:space-between;gap:.45rem .8rem;margin-bottom:.9rem}}
.tds-cg{{gap:.45rem;flex-wrap:wrap}}
.tds-lb{{font:500 .65rem var(--fm);letter-spacing:.09em;text-transform:uppercase;color:var(--if)}}
.tds-seg{{display:inline-flex;background:var(--sf);border:1px solid var(--l);border-radius:10px;padding:2px;gap:2px}}
.tds-seg button{{border:0;background:none;color:var(--is);font-size:.77rem;font-weight:500;padding:.29rem .58rem;border-radius:7px;white-space:nowrap;transition:.12s}}
.tds-seg button:hover{{color:var(--i)}}
.tds-seg button[aria-pressed="true"]{{background:#fff;color:var(--p0);font-weight:600;box-shadow:0 1px 2px rgba(13,33,25,.12)}}
/* Festive mini kit: cobalt-teal Blue Man PVC pipes + brass caps + brushed-gold bell */
.tds-kt{{display:flex;align-items:flex-end;gap:.5rem;margin-bottom:.48rem}}
.tds-pp{{flex:1 1 auto;display:grid;grid-template-columns:repeat(6,1fr);gap:.36rem;align-items:end;height:88px}}
.tds-p{{
  position:relative;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  padding:0 0 .35rem;border-radius:9px 9px 6px 6px;border:1px solid #0d2b3b;
  background:linear-gradient(90deg,#10384d,#1f5e7a 36%,#0d2d3f);color:#f3ede0;touch-action:manipulation;
  box-shadow:inset 0 -3px 6px rgba(0,0,0,.28),0 2px 4px -2px rgba(13,33,25,.35);
  transition:transform .14s cubic-bezier(.2,1.2,.3,1),background .1s,box-shadow .14s,border-color .1s;
}}
.tds-p::before{{
  content:"";position:absolute;top:0;left:0;right:0;height:8px;border-radius:8px 8px 3px 3px;
  background:linear-gradient(90deg,#a67827,#f0cb75 42%,#9a6d20);
  border-bottom:1px solid rgba(20,14,4,.35);
}}
.tds-p:hover{{border-color:var(--gd)}}
.tds-p[data-i="0"]{{height:88px}}.tds-p[data-i="1"]{{height:80px}}.tds-p[data-i="2"]{{height:72px}}
.tds-p[data-i="3"]{{height:65px}}.tds-p[data-i="4"]{{height:58px}}.tds-p[data-i="5"]{{height:52px}}
.tds-p.hi{{
  transform:translateY(-4px);border-color:#9b6d1e;
  background:linear-gradient(90deg,#c48e2c,#f7d98b 40%,#b07b1f);color:#1a1306;
  box-shadow:0 0 0 2px rgba(243,210,133,.5),0 7px 16px -5px rgba(196,142,44,.65);transition-duration:.03s;
}}
.tds-p.hi::before{{background:linear-gradient(90deg,#e0b050,#fff2c2 45%,#cfa042)}}
.tds-p .n{{font:600 .69rem/1.1 var(--fm)}}.tds-p .k{{font:400 .59rem var(--fm);color:rgba(243,210,133,.82);margin-top:2px}}
.tds-p.hi .k{{color:rgba(26,19,6,.72)}}
.tds-bl{{
  flex:0 0 112px;height:88px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.16rem;
  border-radius:12px;border:1px solid #a87620;
  background:linear-gradient(148deg,#fae5ad,#dfb052 52%,#c48d2c);color:#231706;
  box-shadow:inset 0 1px 0 rgba(255,250,232,.88),inset 0 -2px 5px rgba(110,72,12,.28),0 2px 6px -2px rgba(110,72,12,.38);
  touch-action:manipulation;transition:transform .14s cubic-bezier(.2,1.2,.3,1),box-shadow .15s;
}}
.tds-bl:hover{{border-color:#875b12}}
.tds-bl.hi{{
  transform:scale(1.03);background:linear-gradient(148deg,#fff6d6,#f4ca6c 52%,#dca338);border-color:var(--rd);
  box-shadow:0 0 0 3px rgba(243,210,133,.65),0 10px 20px -6px rgba(196,141,44,.72);transition-duration:.03s;
}}
.tds-blt{{font:700 .76rem var(--fm);letter-spacing:.05em}}
.tds-blh{{font:500 .65rem var(--fm);font-variant-numeric:tabular-nums;opacity:.86}}
.tds-blk{{font:400 .59rem var(--fm);opacity:.66}}
.tds-dr{{display:grid;grid-template-columns:repeat(7,1fr);gap:.32rem;margin-bottom:.85rem}}
.tds-d{{
  display:flex;align-items:center;justify-content:center;gap:.22rem;height:32px;padding:0 .22rem;
  border-radius:8px;border:1px solid var(--l);background:var(--sf);color:var(--is);
  font-size:.74rem;font-weight:500;touch-action:manipulation;transition:.14s;
}}
.tds-d:hover{{border-color:#b2a895;color:var(--i)}}
.tds-d kbd{{font:400 .61rem var(--fm);opacity:.58}}
.tds-d.hi{{background:var(--p1);border-color:var(--gd);color:#fbf6eb;transform:translateY(1px);transition-duration:.025s}}
.tds-d.hi kbd{{color:var(--gdh);opacity:.9}}
.tds-th{{display:flex;align-items:center;gap:.6rem;padding-top:.7rem;border-top:1px solid var(--l)}}
.tds-tt{{position:relative;flex:1 1 auto;height:7px;border-radius:999px;background:#e4ddd0;overflow:hidden}}
.tds-tf{{position:absolute;inset:0;border-radius:999px;background:linear-gradient(90deg,#2b7549,#6d943b 38%,#d19628 68%,#b5282c);clip-path:inset(0 100% 0 0);-webkit-clip-path:inset(0 100% 0 0);transition:clip-path .09s linear,-webkit-clip-path .09s linear}}
.tds-tw{{position:absolute;top:0;bottom:0;width:1.5px;background:rgba(13,33,25,.34);pointer-events:none}}
.tds-tv{{font:400 .7rem var(--fm);font-variant-numeric:tabular-nums;color:var(--gn);flex:0 0 auto;min-width:9.2rem;text-align:right}}
.tds-tv.wm{{color:var(--am)}}.tds-tv.ht{{color:var(--rd)}}
.tds-cmd{{margin-top:.62rem;display:flex;align-items:center;gap:.6rem;background:var(--p0);color:#f3ede0;border-radius:12px;padding:.55rem .62rem .55rem .9rem;border:1px solid rgba(217,169,78,.36)}}
.tds-cmd code{{flex:1 1 auto;min-width:0;overflow-x:auto;white-space:nowrap;font:400 .73rem var(--fm);color:#f0e8d6;background:none;border:0;padding:2px 0;scrollbar-width:thin}}
.tds-cp{{flex:0 0 auto;font-family:var(--fm)!important;font-size:.71rem;font-weight:600;color:#fbf6eb;background:rgba(243,210,133,.14);border:1px solid rgba(217,169,78,.38);border-radius:8px;padding:.32rem .7rem;transition:.14s}}
.tds-cp:hover{{background:rgba(243,210,133,.24)}}
.tds-cp.ok{{background:var(--rd);border-color:var(--rd);color:#fff}}
@media(max-width:640px){{
  .tds-sim{{border-radius:16px}}
  .tds-hdr{{padding:2.2rem .75rem .78rem}}
  .tds-ttl{{font-size:1.1rem}}.tds-sp{{width:28px;height:13px}}
  .tds-badge{{font-size:.6rem;padding:.24rem .62rem;gap:.36rem;max-width:19.5rem;border-radius:12px}}
  .tds-ios{{display:block}}
  .tds-st{{padding:1.65rem 1rem 1.25rem}}
  .tds-hw{{width:min(100%,286px)}}
  .tds-twl{{width:93%;top:9px;bottom:9px}}
  .tds-dk{{padding:.8rem .78rem .85rem}}
  .tds-tr{{flex-wrap:nowrap;gap:.48rem}}
  .tds-play{{min-width:78px;height:36px;padding:0 .78rem;font-size:.82rem;gap:.3rem}}
  .tds-pc{{flex:1 1 auto;min-width:0}}
  .tds-sec{{font-size:.76rem}}.tds-tm{{font-size:.65rem}}
  .tds-ci{{font-size:.62rem;padding:.3rem .42rem}}
  .tds-bl{{flex:0 0 82px}}.tds-blt{{font-size:.69rem}}.tds-blh{{font-size:.58rem}}
  .tds-dr{{grid-template-columns:repeat(4,1fr)}}.tds-d kbd{{display:none}}
  .tds-tv{{min-width:7rem;font-size:.66rem}}
}}
@media(max-width:420px){{.tds-seg button{{font-size:.72rem;padding:.27rem .46rem}}.tds-p .n{{font-size:.62rem}}.tds-pill{{font-size:.77rem;padding:.3rem .66rem}}}}
@media(prefers-reduced-motion:reduce){{.tds-hdr::before,.tds-hdr::after,.tds-bg,.tds-hw.vb{{animation:none!important}}}}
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
        f'data-t="{i}" aria-pressed="{"true" if i == 0 else "false"}"'
        f'{" title=\"We Wish You a Merry Christmas (Handbell Choir)\"" if slug == "we-wish-you-a-merry-christmas" else ""}>'
        f"{label}</button>"
        for i, (slug, label) in enumerate(EMBEDDED_PRESETS)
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
    lights = _fairy_lights_svg()
    sprig_l = _PINE_SPRIG.format(cls="")
    sprig_r = _PINE_SPRIG.format(cls=" r")
    return _min_html(f"""
<div class="tds-w" data-tds>
{intro}<section class="tds-sim" aria-label="Interactive Holiday Magic Trackpad audio preview">
<div class="tds-hdr">
{lights}
<div class="tds-ttl-r">{sprig_l}<p class="tds-ttl">Holiday Magic Trackpad</p>{sprig_r}</div>
<div class="tds-sub">
<span class="tds-badge"><span class="tds-dot" aria-hidden="true"></span><span>Browser audio preview · Clone on macOS to vibrate real glass</span></span>
<span class="tds-ios">Turn off silent switch on iPhone</span>
</div>
<div class="tds-tracks" role="group" aria-label="Track selector">{tbtns}<button type="button" class="tds-pill tds-cust" data-t="c" aria-pressed="false"></button><button type="button" class="tds-pill tds-load" data-a="ld" title="Open presets/silver-bells.json or a custom score JSON locally">Load .json</button><input type="file" accept=".json,application/json" data-f hidden /></div>
</div>
<div class="tds-st" data-st data-s="wood">
<div class="tds-twl" aria-hidden="true"></div>
<div class="tds-hw" data-hw>
<div class="tds-shd" aria-hidden="true"></div>
<div class="tds-cb" aria-hidden="true"><div class="tds-cw"></div><div class="tds-btp"></div><div class="tds-plg"></div></div>
<div class="tds-pwr" aria-hidden="true"></div>
<div class="tds-fr"><div class="tds-gk">
<div class="tds-pad" data-pd role="button" tabindex="0" aria-label="Virtual Apple Magic Trackpad. Tap to play notes; hold while playing to mute.">
<div class="tds-rs" data-rs aria-hidden="true"></div>
<span class="tds-ph" data-ph>Tap glass · Hold to mute</span>
<div class="tds-ov" aria-hidden="true"><span class="tds-fg" data-f1 style="left:46%;top:54%"></span><span class="tds-fg r" data-f2 style="left:54%;top:49%"></span><span class="tds-dp">DAMPED · fingers on glass</span></div>
</div>
</div></div>
</div>
</div>
<div class="tds-dk">
<div class="tds-err" data-er role="alert"></div>
<div class="tds-tr">
<button type="button" class="tds-play" data-a="pl" aria-label="Play"><svg viewBox="0 0 12 14" aria-hidden="true" data-ip><path d="M1 1.2v11.6L11 7z"/></svg><svg viewBox="0 0 12 12" aria-hidden="true" data-is style="display:none"><rect x="1.5" y="1.5" width="9" height="9" rx="1.4"/></svg><span data-pl>Play</span></button>
<div class="tds-pc">
<div class="tds-m"><span class="tds-sec" data-sc>Act 1: Bare Glass Bells</span><span class="tds-tm" data-tm>0:00 / 0:40</span></div>
<div class="tds-bh" data-bh role="slider" tabindex="0" aria-label="Playback position" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="tds-bar"><div class="tds-bf" data-bf></div><div class="tds-bt" data-bt></div></div></div>
</div>
<button type="button" class="tds-ci" data-a="ci" aria-pressed="false" title="Include 1-bar rimshot count-in">Count-in</button>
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
</div>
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
  const lt = $("[data-lt]"), hw = $("[data-hw]");
  const bhz = $("[data-bhz]"), tf = $("[data-tf]"), tw = $("[data-tw]"), tv = $("[data-tv]");
  let ltTm = null;

  const err = (m) => { er.textContent = m || ""; er.classList.toggle("on", !!m); };
  const flash = (v, hz) => {
    const k = v === "sub_kick" ? "kick" : v === "clap" ? "snare" : v === "hat_open" ? "hat_closed" : (v === "tom_high" || v === "tom_floor") ? "tom_mid" : v;
    const e = btns.get(k);
    if (e) { e.classList.add("hi"); clearTimeout(htm.get(k)); htm.set(k, setTimeout(() => e.classList.remove("hi"), 125)); }
    if (v === "bell" && hz) bhz.textContent = hzN(hz) + " · " + Math.round(hz) + " Hz";
    if (!au.dm && lt && (v === "bell" || v === "kick" || v === "sub_kick" || v === "snare" || v === "crash")) {
      lt.classList.add("pls");
      if (v === "bell") lt.classList.add("bgl");
      clearTimeout(ltTm);
      ltTm = setTimeout(() => lt.classList.remove("pls", "bgl"), 150);
    }
    if (!au.dm && hw && st.dataset.s === "wood" && (v === "kick" || v === "sub_kick" || v === "snare" || v === "crash" || v === "bell")) {
      hw.classList.remove("vb");
      void hw.offsetWidth;
      hw.classList.add("vb");
    }
  };
  const rip = (x, y, sf, gd) => {
    const now = performance.now();
    if (sf && now - lRp < 95) return;
    if (sf) lRp = now;
    if (rs.childElementCount > 10) rs.firstElementChild.remove();
    const d = document.createElement("span");
    d.className = "tds-r" + (gd ? " gd" : "") + (sf ? " sf" : "");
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
          rip(clamp(x, 10, 90), clamp(y, 16, 84), true, ev.v === "bell");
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
    ph.textContent = on ? "Hold glass to mute" : "Tap glass · Hold to mute";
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
  const dampOn = (x, y) => { posFg(x, y); pd.classList.add("dm"); if (lt) lt.classList.add("dm"); au.setDamp(true); };
  const dampOff = () => { pdDn = false; clearTimeout(pdTm); pdTm = null; pd.classList.remove("dm"); if (lt) lt.classList.remove("dm"); au.setDamp(false); };
  pd.addEventListener("pointerdown", (e) => {
    e.preventDefault(); au.up(); pdDn = true;
    try { pd.setPointerCapture(e.pointerId); } catch (_) {}
    const r = pd.getBoundingClientRect(), x = clamp((e.clientX - r.left) / Math.max(1, r.width), 0, 1), y = clamp((e.clientY - r.top) / Math.max(1, r.height), 0, 1);
    rip(x * 100, y * 100, false, !play && y < 0.5);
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
  pd.addEventListener("keydown", (e) => { if (!e.repeat && e.key === "Enter") { e.preventDefault(); if (play) dampOn(50, 52); else { rip(50, 35, false, true); manual("bell"); } } });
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
        "%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20viewBox='0%200%2032%2032'%3E"
        "%3Crect%20width='32'%20height='32'%20rx='8'%20fill='%23132e24'/%3E"
        "%3Crect%20x='5'%20y='8'%20width='22'%20height='16'%20rx='3.5'%20fill='%23f4f6f8'%20stroke='%23c4cad2'%20stroke-width='1.2'/%3E"
        "%3Ccircle%20cx='16'%20cy='16'%20r='3'%20fill='%23d9a94e'/%3E%3C/svg%3E"
    )
    shell_css = _min_css("""
      :root{--sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
        --display:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Times New Roman",serif;
        --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;}
      *{box-sizing:border-box}
      body{margin:0;min-height:100vh;color:#fbf6eb;font-family:var(--sans);font-weight:300;line-height:1.65;-webkit-font-smoothing:antialiased;
        background:radial-gradient(ellipse 80% 50% at 50% 16%,rgba(232,188,100,.15),transparent 62%),
          radial-gradient(ellipse 60% 45% at 50% 78%,rgba(168,36,40,.08),transparent 65%),
          linear-gradient(180deg,#091812,#112920 48%,#091711);
        overflow-x:hidden;}
      .snow,.snow::after{content:"";position:fixed;inset:-160px 0 0;pointer-events:none;z-index:0;background-repeat:repeat}
      .snow{background-image:
        radial-gradient(2.2px 2.2px at 42px 34px,rgba(255,250,240,.52),transparent 72%),
        radial-gradient(1.7px 1.7px at 148px 82px,rgba(255,248,232,.4),transparent 72%),
        radial-gradient(2.4px 2.4px at 264px 48px,rgba(255,250,240,.46),transparent 72%),
        radial-gradient(1.6px 1.6px at 96px 136px,rgba(255,248,232,.36),transparent 72%),
        radial-gradient(2px 2px at 218px 148px,rgba(255,250,240,.48),transparent 72%);
        background-size:300px 180px;animation:snow-f 19s linear infinite}
      .snow::after{background-image:
        radial-gradient(3.2px 3.2px at 78px 66px,rgba(255,250,240,.34),transparent 72%),
        radial-gradient(2.4px 2.4px at 244px 118px,rgba(243,210,133,.32),transparent 72%),
        radial-gradient(2.8px 2.8px at 332px 28px,rgba(255,250,240,.3),transparent 72%);
        background-size:380px 220px;animation:snow-f 29s linear infinite}
      @keyframes snow-f{0%{transform:translateY(0)}100%{transform:translateY(180px)}}
      .wrap{position:relative;z-index:1;max-width:44rem;margin:0 auto;padding:1.45rem 1.35rem 2.4rem}
      body .tds-w{margin:.9rem 0 0}
      .eyebrow{font-family:var(--mono);font-size:.73rem;letter-spacing:.12em;text-transform:uppercase;color:#e6c274;margin-bottom:.6rem}
      h1{font-family:var(--display);font-weight:700;font-size:2.05rem;line-height:1.15;margin:0 0 .6rem;color:#fbf6eb;text-shadow:0 2px 18px rgba(0,0,0,.35)}
      .lede{font-size:1.02rem;color:#dcd4c3;margin:0 0 .8rem}
      .nav-links{display:flex;flex-wrap:wrap;gap:.45rem 1.2rem;font-size:.89rem;margin-bottom:.35rem}
      a{color:#f0cb7d;text-decoration-thickness:1px;text-underline-offset:2px}
      a:hover{color:#fae2a8}
      .keys-note{font-family:var(--mono);font-size:.72rem;color:rgba(224,214,192,.78);margin:.85rem 0 0;text-align:center}
      footer{margin-top:2.4rem;padding-top:1.3rem;border-top:1px solid rgba(217,169,78,.28);font-size:.84rem;color:rgba(220,210,188,.76);display:flex;flex-wrap:wrap;justify-content:space-between;gap:.6rem}
      @media(max-width:600px){.wrap{padding:1.75rem .9rem 2.8rem}h1{font-size:1.58rem}}
      @media(prefers-reduced-motion:reduce){.snow,.snow::after{animation:none!important}}
    """)
    markup = _widget_markup(include_intro=False)
    return f"""<!doctype html>
<!-- Generated by tools/build_web_demo.py. Do not edit by hand; re-run to rebuild. -->
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<link rel="icon" type="image/svg+xml" href="{favicon}" />
<title>Holiday Magic Trackpad Simulator · trackpad-drum-solo</title>
<meta name="description" content="Zero-backend Web Audio preview of trackpad-drum-solo: 19-voice Force Touch synthesis, bare-wood vs. folded-towel switch, and hold-to-mute glass." />
<style>{shell_css}{widget_css}</style>
</head>
<body data-tds-standalone="1">
<div class="snow" aria-hidden="true"></div>
<main class="wrap">
<div class="eyebrow">Christmas Eve Preview · trackpad-drum-solo</div>
<h1>Holiday Magic Trackpad Simulator</h1>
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
