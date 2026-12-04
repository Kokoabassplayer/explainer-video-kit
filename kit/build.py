"""Explainer video kit: script (YAML) + capture (clean shots + rects) -> narrated, annotated product video.

    ./make-video scripts/demo.yaml                    # -> out/<id>.mp4, -poster.png, -blurb.txt, check/

Pipeline: TTS every line in one fixed narrator voice (cached) -> timeline from the real line lengths ->
HyperFrames composition from one motion system (timing tokens below, colours from the theme) -> render ->
mux narration -> poster + blurb -> 1-fps self-check (every second of a step shows an annotation; no dead air;
no label or pin over interface text).

Two step layouts (script key `layout`):
  classic  the app fills the stage; ring + label beside it in free space, step badge, HUD tag.
  rail     the app sits in a clipped frame on the left; a ring and a numbered pin mark the target, the number is
           explained in a rail on the right (no text over the interface); a step progress bar on top, an optional
           phase tag, an optional item tray under the rail, and a cursor that moves and clicks (`click: true`).
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import voice  # noqa: E402

KIT = Path(__file__).resolve().parent.parent
ASSETS = KIT / "kit" / "assets"
W, H = 1920, 1080
HYPERFRAMES = os.environ.get("HYPERFRAMES", "hyperframes@0.10.15")
MIN_FREE = int(os.environ.get("KIT_MIN_FREE", "30"))  # % free memory before a render may start (macOS)

# ---- Motion + layout tokens: the same for every video -------------------------------------------------------
T = {
    "lead": 0.35,        # silence before the first line of a scene
    "gap": 0.22,         # breath between lines
    "tail": 0.45,        # hold after the last line of a scene
    "cam": 0.85,         # camera move between steps (power2.inOut)
    "fade": 0.35,        # crossfade between shots
    "mark_in": 0.55,     # ring draw-on
    "mark_after_cam": -0.15,  # rings start in the last, nearly still part of the camera ease
    "badge_in": 0.45,    # soft spring
    "label_in": 0.4,
    "out": 0.25,         # annotations leave before the camera moves
    "min_scene": 2.6,
    "step_min": 3.6,     # every step holds long enough to read its annotation
    "step_tail": 0.9,
    "title_min": 3.2,
}
EASE = {"out": "power3.out", "inout": "power2.inOut", "spring": "back.out(1.25)", "soft": "power2.out",
        "pop": "back.out(2.2)"}
COL: dict = {}       # filled from the theme (theme/<name>.yaml) by load_theme()
BRAND: dict = {}     # mark / wordmark / check SVG from the theme
STR: dict = {}       # on-screen words (before, after, step n of m, summary) in the script's language
BASE_SCALE = 1.2
FOCUS_Y = 455
SUB_BOTTOM = 44
MAX_ZOOM = 2.2
# rail layout (stage px): the app frame on the left, the explanation rail on the right
FX, FY, FW, FH = 64, 120, 1056, 810
ZX, ZY, ZW, ZH = 1176, 120, 680, 810
TRAY_Y = 430         # tray top inside the rail (rail px)
PIN = 56             # numbered pin diameter


def load_theme(name: str, lang: str, brand_name: str | None) -> str:
    """Theme file -> COL, BRAND, STR. Returns the language used."""
    path = KIT / "theme" / f"{name}.yaml"
    if not path.exists():
        raise SystemExit(f"theme not found: {path}")
    th = yaml.safe_load(path.read_text(encoding="utf-8"))
    COL.clear()
    COL.update(th["colors"])
    lang = lang or th.get("lang", "en")
    strings = th.get("strings", {})
    STR.clear()
    STR.update(strings.get(lang) or strings.get("en") or next(iter(strings.values())))
    name_ = brand_name or th["brand"].get("name", "")
    BRAND.clear()
    BRAND["mark"] = th["brand"]["mark"].strip()
    BRAND["wordmark"] = th["brand"]["wordmark"].strip().replace("{name}", html.escape(name_))
    BRAND["check"] = (f'<svg viewBox="0 0 24 24" width="{{s}}" height="{{s}}"><circle cx="12" cy="12" r="11" fill="{COL["brand"]}"/>'
                      f'<path d="M7 12.5l3.2 3.2L17 9" fill="none" stroke="{COL["on_brand"]}" stroke-width="2.4" stroke-linecap="round" '
                      'stroke-linejoin="round"/></svg>')
    return lang


@dataclass
class Line:
    text: str
    wav: Path | None = None
    dur: float = 0.0
    start: float = 0.0  # absolute


@dataclass
class Scene:
    kind: str
    spec: dict
    lines: list[Line] = field(default_factory=list)
    start: float = 0.0
    dur: float = 0.0


def say_list(v) -> list[str]:
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)


# ---- TTS --------------------------------------------------------------------------------------------------------
def synthesize(scenes: list[Scene], backend: str, lang: str, report: Path | None = None) -> None:
    texts = [ln.text for s in scenes for ln in s.lines]
    paths = voice.speak_many(texts, backend=backend)
    if backend != "fake":
        import check_lines  # ASR round-trip: regenerate a line Whisper cannot read back (max 2 retries)
        for attempt in range(3):
            prev = json.loads(report.read_text()) if report and report.exists() else []
            want = [(t, str(paths[t])) for t in dict.fromkeys(texts)]
            if attempt == 0 and [(r["text"], r["wav"]) for r in prev] == want and all(r["ok"] for r in prev):
                break  # same lines, same audio, already read back fine
            res = check_lines.run([(t, paths[t]) for t in dict.fromkeys(texts)], lang=lang)
            if res is None:  # no Whisper on this machine: the read-back check is skipped
                break
            bad = [r["text"] for r in res if not r["ok"]]
            if report:
                report.write_text(json.dumps(res, ensure_ascii=False, indent=2))
            if not bad or attempt == 2:
                for r in res:
                    if not r["ok"]:
                        print(f"  ! line still unclear after retries: {r['text']} -> {r['heard']}", file=sys.stderr)
                break
            print(f"  regenerating {len(bad)} unclear line(s): {bad}")
            for t in bad:
                paths[t].unlink(missing_ok=True)
            paths.update(voice.speak_many(bad, backend=backend))
    for s in scenes:
        for ln in s.lines:
            ln.wav = paths[ln.text]
            ln.dur = voice.duration(ln.wav)


# ---- Timeline ---------------------------------------------------------------------------------------------------
def lay_out(scenes: list[Scene]) -> float:
    t = 0.0
    for s in scenes:
        s.start = t
        cur = t + T["lead"] + (0.55 if s.kind == "step" else 0.0) + float(s.spec.get("pre", 0))
        for i, ln in enumerate(s.lines):
            if i:
                cur += T["gap"]
            ln.start = cur
            cur += ln.dur
        end = cur + (T["step_tail"] if s.kind == "step" else T["tail"]) + float(s.spec.get("hold", 0))
        floor = T["title_min"] if s.kind == "title" else T["step_min"] if s.kind == "step" else T["min_scene"]
        s.dur = max(end - t, floor)
        t += s.dur
    return t


# ---- Geometry ---------------------------------------------------------------------------------------------------
def union(rects):
    l = min(r[0] for r in rects); t = min(r[1] for r in rects)
    r_ = max(r[0] + r[2] for r in rects); b = max(r[1] + r[3] for r in rects)
    return [l, t, r_ - l, b - t]


def camera(focus, vw, vh, zoom_max=MAX_ZOOM):
    """Classic layout: (scale, x, y) of the app window on the 1920x1080 stage."""
    if focus is None:
        s = BASE_SCALE
        return s, (W - vw * s) / 2, (H - vh * s) / 2 - 14
    x, y, w, h = focus
    pad = 36
    x, y, w, h = x - pad, y - pad, w + 2 * pad, h + 2 * pad
    s = min(W * 0.8 / w, 780 / h, zoom_max)
    s = max(s, BASE_SCALE)
    cx, cy = x + w / 2, y + h / 2
    tx, ty = W / 2 - s * cx, FOCUS_Y - s * cy
    if vw * s >= W:
        tx = min(0, max(W - vw * s, tx))
    else:
        tx = (W - vw * s) / 2
    if vh * s >= H:
        ty = min(0, max(H - vh * s - 230, ty))  # may pass the page bottom so a low target stays above the subtitles
    else:
        ty = (H - vh * s) / 2 - 14
    return s, tx, ty


def camera_rail(focus, vw, vh, zoom_max=MAX_ZOOM):
    """Rail layout: (scale, x, y) in stage px of the app inside the clipped frame (FX, FY, FW, FH)."""
    fit = min(FW / vw, FH / vh)
    if focus is None:
        s = fit
        return s, FX + (FW - vw * s) / 2, FY + (FH - vh * s) / 2
    x, y, w, h = focus
    pad = 22
    x, y, w, h = x - pad, y - pad, w + 2 * pad, h + 2 * pad
    s = max(min(FW * 0.95 / w, (FH - 150) * 0.92 / h, zoom_max), fit)
    cx, cy = x + w / 2, y + h / 2
    tx, ty = FX + FW / 2 - s * cx, FY + (FH - 150) / 2 - s * cy
    tx = min(FX, max(FX + FW - vw * s, tx)) if vw * s >= FW else FX + (FW - vw * s) / 2
    ty = min(FY, max(FY + FH - vh * s, ty)) if vh * s >= FH else FY + (FH - vh * s) / 2
    return s, tx, ty


def to_stage(rect, cam):
    s, tx, ty = cam
    return [tx + s * rect[0], ty + s * rect[1], s * rect[2], s * rect[3]]


def text_width(text: str, size: float) -> float:
    n = 0.0
    for ch in text:
        o = ord(ch)
        if 0x0E31 == o or 0x0E34 <= o <= 0x0E3A or 0x0E47 <= o <= 0x0E4E:
            continue
        n += 0.3 if ch == " " else (0.62 if 0x0E00 <= o <= 0x0E7F else 0.56)
    return n * size


# ---- HTML -------------------------------------------------------------------------------------------------------
def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def rich(s: str) -> str:
    """Escaped text with **bold** spans (rail rows)."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(s))


def plain(s: str) -> str:
    return str(s).replace("**", "")


class Comp:
    def __init__(self) -> None:
        self.body: list[str] = []
        self.js: list[str] = []
        self.n = 0
        self.events: list[dict] = []  # for the self-check: visible annotation changes
        self.overlaps: list[dict] = []  # label/badge/pin boxes vs UI text (stage px²); must all be 0

    def uid(self, p: str) -> str:
        self.n += 1
        return f"{p}{self.n}"

    def tw(self, sel: str, method: str, vars_: dict, at: float, from_vars: dict | None = None) -> None:
        v = json.dumps(vars_)
        if method == "fromTo":
            self.js.append(f'tl.fromTo("{sel}", {json.dumps(from_vars)}, {v}, {at:.3f});')
        else:
            self.js.append(f'tl.{method}("{sel}", {v}, {at:.3f});')


def fonts_css() -> str:
    faces = []
    for w in (400, 500, 600, 700):
        faces.append(f"@font-face{{font-family:'Sarabun';src:url(assets/sarabun-thai-{w}-normal.woff2) format('woff2');"
                     f"font-weight:{w};font-display:swap;unicode-range:U+0E01-0E5B,U+200C-200D,U+25CC}}")
        faces.append(f"@font-face{{font-family:'Sarabun';src:url(assets/sarabun-latin-{w}-normal.woff2) format('woff2');"
                     f"font-weight:{w};font-display:swap;unicode-range:U+0000-00FF,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212}}")
    faces.append("@font-face{font-family:'Jakarta';src:url(assets/plus-jakarta-sans-latin-wght-normal.woff2) format('woff2');"
                 "font-weight:200 800;font-display:swap;unicode-range:U+0000-00FF,U+2000-206F}")
    return "\n".join(faces)


CSS = """
*{box-sizing:border-box}
body{margin:0;background:%(stage)s;font-family:'Sarabun','Jakarta',sans-serif;color:%(ink)s;-webkit-font-smoothing:antialiased}
#root{position:relative;width:1920px;height:1080px;overflow:hidden}
.fill{position:absolute;inset:0}
.bg{position:absolute;inset:0;background:%(stage)s}
.scene{position:absolute;inset:0;width:1920px;height:1080px;overflow:hidden}
.card{position:absolute;inset:0;background:%(canvas)s}
.wm{display:inline-flex;align-items:flex-start;font-family:'Jakarta',sans-serif;font-weight:760;letter-spacing:-.035em;line-height:1}
.wm .sq{font-size:.6em;margin-top:-.16em;margin-left:.06em;color:%(brand_text)s;font-weight:800}
.brand{position:absolute;display:flex;align-items:center;gap:14px;font-size:34px}
.kicker{display:inline-block;padding:10px 22px;border-radius:999px;background:%(brand_soft)s;color:%(brand_text)s;font-weight:600;font-size:30px}
.headline{font-weight:700;font-size:84px;line-height:1.22;letter-spacing:-.01em;max-width:1480px;text-align:center}
.headline .w{display:inline-block;white-space:pre}
.sub{font-size:40px;color:%(muted)s;font-weight:500;max-width:1400px;text-align:center;line-height:1.4}
.center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:34px;padding-bottom:90px}
.tag{display:inline-flex;align-items:center;gap:12px;padding:12px 28px;border-radius:999px;font-weight:700;font-size:38px}
.tag.before{background:%(before_soft)s;color:%(before)s}
.tag.after{background:%(brand_soft)s;color:%(brand_text)s}
.pillw{position:absolute;width:0;height:0;display:flex;align-items:center;justify-content:center}
.pill{flex:none;padding:18px 30px;border-radius:18px;background:#fff;border:2px dashed %(before_line)s;color:%(before_ink)s;font-size:40px;font-weight:600;box-shadow:0 10px 30px rgba(0,0,0,.06);white-space:nowrap}
.pill .x{color:%(before)s;margin-left:10px}
.tidy{display:inline-flex;align-items:center;gap:18px;padding:22px 34px;border-radius:22px;background:#fff;border:2px solid %(brand)s;font-size:44px;font-weight:600;box-shadow:0 18px 50px rgba(0,0,0,.10)}
.after-wipe{position:absolute;inset:0;overflow:hidden}
.after-inner{position:absolute;inset:0;background:%(brand_soft)s}
.window{position:absolute;left:0;top:0;width:%(vw)spx;height:%(vh)spx;transform-origin:0 0;border-radius:18px;overflow:hidden;background:#fff;box-shadow:0 30px 80px rgba(0,0,0,.16),0 0 0 1px rgba(0,0,0,.06)}
.window img{position:absolute;left:0;top:0;width:%(vw)spx;height:%(vh)spx;opacity:0}
.ann{position:absolute;left:0;top:0;width:1920px;height:1080px;pointer-events:none}
.dim{position:absolute;left:0;top:0;opacity:0}
.badge{position:absolute;width:64px;height:64px;border-radius:999px;background:%(brand)s;color:%(on_brand)s;font:800 34px/58px 'Jakarta',sans-serif;text-align:center;border:3px solid #fff;box-shadow:0 8px 22px rgba(0,0,0,.25);opacity:0}
.label{position:absolute;padding:14px 24px;border-radius:18px;background:%(ink)s;color:#fff;font-weight:600;font-size:36px;line-height:1.25;white-space:nowrap;box-shadow:0 12px 30px rgba(0,0,0,.25);opacity:0}
.label.before{background:%(before)s}
.subrow{position:absolute;left:0;right:0;bottom:%(sub_bottom)spx;display:flex;justify-content:center}
.subtitle{position:absolute;bottom:0;max-width:1560px;width:max-content;padding:14px 34px;border-radius:22px;background:rgba(10,10,10,.82);color:#fff;font-weight:600;font-size:44px;line-height:1.35;text-align:center;opacity:0}
.hud{position:absolute;left:40px;top:34px;display:flex;align-items:center;gap:14px;padding:10px 20px 10px 12px;border-radius:999px;background:rgba(255,255,255,.88);box-shadow:0 6px 24px rgba(0,0,0,.08);font-size:28px;font-weight:600;opacity:0}
.hud .tag{font-size:26px;padding:6px 16px}
.node{position:absolute;width:360px;height:200px;border-radius:28px;background:#fff;box-shadow:0 18px 50px rgba(0,0,0,.08);border:2px solid %(line)s;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;text-align:center;opacity:0}
.node .t{font-size:42px;font-weight:700}
.node .d{font-size:28px;color:%(muted)s;font-weight:500;max-width:320px;line-height:1.3}
.node.hi{border-color:%(brand)s;box-shadow:0 18px 50px rgba(0,0,0,.12)}
.bul{display:flex;align-items:center;gap:26px;font-size:50px;font-weight:600;opacity:0;max-width:1400px;line-height:1.3}
.bul svg{flex:none}
.sumtitle{font-size:44px;font-weight:700;color:%(brand_text)s}
/* rail layout */
.frame{position:absolute;left:%(fx)spx;top:%(fy)spx;width:%(fw)spx;height:%(fh)spx;border-radius:26px;overflow:hidden;background:#fff;box-shadow:0 1px 2px rgba(10,10,10,.05),0 26px 70px rgba(10,10,10,.13);opacity:0}
.frame .window{border-radius:0;box-shadow:none}
.clipf{clip-path:inset(%(fy)spx %(fr)spx %(fb)spx %(fx)spx round 26px)}
.pin{position:absolute;width:%(pin)spx;height:%(pin)spx;border-radius:999px;background:%(brand)s;color:%(on_brand)s;font:800 30px/1 'Jakarta',sans-serif;border:3.5px solid #fff;display:flex;align-items:center;justify-content:center;box-shadow:0 6px 18px rgba(0,0,0,.28);opacity:0}
.pin.before{background:%(before)s;color:#fff}
.zone{position:absolute;left:%(zx)spx;top:%(zy)spx;width:%(zw)spx;height:%(zh)spx}
.lgr{position:absolute;left:0;right:0;display:flex;align-items:flex-start;gap:20px;opacity:0}
.lgp{flex:none;width:46px;height:46px;border-radius:999px;background:%(brand)s;color:%(on_brand)s;font:800 25px/46px 'Jakarta',sans-serif;text-align:center;box-shadow:0 6px 16px rgba(0,0,0,.18)}
.lgr.before .lgp{background:%(before)s;color:#fff}
.lgt{font-size:40px;font-weight:600;line-height:1.3;color:%(ink)s;padding-top:3px}
.lgt b{font-weight:700;color:%(brand_text)s}
.lgr.before .lgt b{color:%(before)s}
.prog{position:absolute;left:64px;top:46px;display:flex;align-items:center;gap:10px;opacity:0}
.seg{width:56px;height:10px;border-radius:5px;background:%(line)s;overflow:hidden}
.seg i{display:block;width:100%%;height:100%%;border-radius:5px;background:%(ink)s;transform:scaleX(0);transform-origin:0 50%%}
.progl{position:relative;margin-left:16px;height:36px;font-size:26px;font-weight:600;color:%(muted)s;white-space:nowrap}
.progl span{position:absolute;left:0;top:2px;opacity:0}
.phase{position:absolute;right:64px;top:40px;display:inline-flex;align-items:center;height:44px;padding:0 18px;border-radius:999px;background:%(brand_soft)s;color:%(brand_text)s;font-size:25px;font-weight:600;opacity:0;white-space:nowrap}
.phase.before{background:%(before_soft)s;color:%(before)s}
#cur{position:absolute;left:0;top:0;opacity:0;transform-origin:0 0}
#curIn{transform-origin:5px 3.5px;display:block;width:34px;height:40px}
.rip{fill:none;stroke:%(brand)s;stroke-linecap:round;opacity:0}
.tray{position:absolute;left:0;right:0;opacity:0}
.trcap{position:absolute;left:0;top:0;height:40px;font-size:28px;font-weight:600;color:%(muted)s;white-space:nowrap}
.trcap span{position:absolute;left:0;top:0;opacity:0}
.it{position:absolute;width:19.6em;height:20.6em;border-radius:2em;border:2px solid %(line)s;background:%(canvas)s;box-shadow:0 1.6em 3.6em rgba(10,10,10,.09);opacity:0}
.it.ghost{border-style:dashed;border-color:%(ghost)s;background:transparent;box-shadow:none}
.it .no{position:absolute;left:8.2%%;top:6.8%%;width:15.3%%;height:14.6%%;border-radius:28%%;background:%(stage)s;color:%(muted)s;display:flex;align-items:center;justify-content:center}
.it .no i{font:700 1.7em/1 'Jakarta',sans-serif;font-style:normal}
.it .tt{position:absolute;left:8.2%%;right:8.2%%;top:24.5%%;font-weight:700;font-size:2.3em;line-height:1.15;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.it .en{position:absolute;left:8.2%%;right:8.2%%;top:52%%;font-weight:500;font-size:2em;line-height:1.2;color:%(muted)s;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.it .bar{position:absolute;left:8.2%%;height:.8em;border-radius:.4em;background:%(line)s}
.it .seal{position:absolute;right:-1.2em;top:-1.2em;width:4em;height:4em;border-radius:999px;background:%(canvas)s;display:flex;align-items:center;justify-content:center;opacity:0;box-shadow:0 .5em 1.4em rgba(0,0,0,.18)}
.it .chip{position:absolute;left:8.2%%;bottom:5.8%%;height:3em;padding:0 1.2em;border-radius:.9em;background:%(brand_soft)s;color:%(brand_text)s;display:flex;align-items:center;gap:.5em;white-space:nowrap;opacity:0}
.it .chip span{font-size:1.8em;font-weight:600;line-height:1}
"""


def scene_title(c: Comp, sp: dict, st: float, du: float) -> None:
    words = sp["headline"].split(" ")
    ws = "".join(f'<span class="w" id="hw{i}">{esc(w)}{" " if i < len(words) - 1 else ""}</span>' for i, w in enumerate(words))
    kicker = f'<span class="kicker" id="tkick">{esc(sp["kicker"])}</span>' if sp.get("kicker") else ""
    sub = f'<div class="sub" id="tsub">{esc(sp["sub"])}</div>' if sp.get("sub") else ""
    c.body.append(f'<div id="title" class="clip scene" data-start="{st:.3f}" data-duration="{du:.3f}" data-track-index="1">'
                  f'<div class="card"></div><div class="brand" id="tbrand" style="left:60px;top:48px">{BRAND["mark"].format(s=46)}{BRAND["wordmark"]}</div>'
                  f'<div class="center">{kicker}<div class="headline">{ws}</div>{sub}</div></div>')
    c.tw("#tbrand", "fromTo", {"opacity": 1, "y": 0, "duration": 0.6, "ease": EASE["out"]}, st + 0.1, {"opacity": 0, "y": -12})
    if kicker:
        c.tw("#tkick", "fromTo", {"opacity": 1, "y": 0, "duration": 0.55, "ease": EASE["out"]}, st + 0.2, {"opacity": 0, "y": 16})
    for i in range(len(words)):
        c.tw(f"#hw{i}", "fromTo", {"opacity": 1, "y": 0, "duration": 0.7, "ease": EASE["out"]}, st + 0.35 + i * 0.07, {"opacity": 0, "y": 44})
    if sub:
        c.tw("#tsub", "fromTo", {"opacity": 1, "y": 0, "duration": 0.6, "ease": EASE["out"]}, st + 0.6 + len(words) * 0.07, {"opacity": 0, "y": 18})
    c.tw("#title .center", "to", {"opacity": 0, "y": -24, "duration": 0.4, "ease": "power2.in"}, st + du - 0.4)
    c.events.append({"t": st + 0.35, "what": "title"})


def scene_before_after(c: Comp, sc: Scene, st: float, du: float) -> None:
    sp = sc.spec
    items = sp.get("items", [])
    rng = [(-520, -150, -4), (430, -170, 3), (-380, 120, 2), (500, 110, -3), (40, 230, -2), (-40, -260, 2)]
    pills = "".join(f'<div class="pillw" style="left:{960 + rng[i % 6][0]}px;top:{560 + rng[i % 6][1]}px">'
                    f'<div class="pill" id="pill{i}">{esc(t)}<span class="x">✕</span></div></div>' for i, t in enumerate(items))
    tidy = sp.get("tidy", "")
    c.body.append(
        f'<div id="ba" class="clip scene" data-start="{st:.3f}" data-duration="{du:.3f}" data-track-index="1">'
        f'<div class="card"></div>'
        f'<div class="fill" id="bwrap"><div style="position:absolute;left:0;right:0;top:120px;display:flex;flex-direction:column;align-items:center;gap:26px">'
        f'<span class="tag before" id="btag">{esc(STR["before"])}</span><div class="headline" id="bhead" style="font-size:66px">{esc(sp["before"])}</div></div>{pills}</div>'
        f'<div class="after-wipe" id="awipe"><div class="after-inner" id="ainner"><div style="position:absolute;left:0;right:0;top:120px;display:flex;flex-direction:column;align-items:center;gap:26px">'
        f'<span class="tag after" id="atag">{esc(STR["after"])}</span><div class="headline" id="ahead" style="font-size:66px">{esc(sp["after"])}</div></div>'
        f'<div style="position:absolute;left:0;right:0;top:560px;display:flex;justify-content:center"><div class="tidy" id="tidy">{BRAND["check"].format(s=52)}<span>{esc(tidy)}</span></div></div>'
        f'</div></div></div>')
    # Before: tag + headline, then the messy pills arrive one by one.
    c.tw("#btag", "fromTo", {"opacity": 1, "scale": 1, "duration": T["badge_in"], "ease": EASE["spring"]}, st + 0.15, {"opacity": 0, "scale": 0.8})
    c.tw("#bhead", "fromTo", {"opacity": 1, "y": 0, "duration": 0.6, "ease": EASE["out"]}, st + 0.3, {"opacity": 0, "y": 24})
    for i in range(len(items)):
        rot = rng[i % 6][2]
        c.tw(f"#pill{i}", "fromTo", {"opacity": 1, "scale": 1, "rotation": rot, "duration": 0.5, "ease": EASE["spring"]}, st + 0.8 + i * 0.35, {"opacity": 0, "scale": 0.85, "rotation": rot})
    # The wipe starts on the first "after" line: pills dissolve to the centre, the after panel sweeps in.
    ai = int(sp.get("after_line", 1))
    tw_at = sc.lines[ai].start - 0.25 if len(sc.lines) > ai else st + du * 0.5
    for i in range(len(items)):
        dx = -rng[i % 6][0]
        dy = -rng[i % 6][1] + 120
        c.tw(f"#pill{i}", "to", {"x": dx, "y": dy, "opacity": 0, "scale": 0.55, "rotation": 0, "duration": 0.7, "ease": EASE["inout"]}, tw_at - 0.1 + i * 0.04)
    c.js.append(f'tl.fromTo("#awipe", {{xPercent: 100}}, {{xPercent: 0, duration: 0.85, ease: "{EASE["inout"]}"}}, {tw_at + 0.25:.3f});')
    c.js.append(f'tl.fromTo("#ainner", {{xPercent: -100}}, {{xPercent: 0, duration: 0.85, ease: "{EASE["inout"]}"}}, {tw_at + 0.25:.3f});')
    c.tw("#tidy", "fromTo", {"opacity": 1, "scale": 1, "y": 0, "duration": 0.6, "ease": EASE["spring"]}, tw_at + 0.95, {"opacity": 0, "scale": 0.86, "y": 20})
    c.events += [{"t": st + 0.15, "what": "before"}, {"t": tw_at + 0.25, "what": "after-wipe"}]


def scene_flow(c: Comp, sp: dict, st: float, du: float) -> None:
    nodes = sp["nodes"]
    n = len(nodes)
    gapx = 140
    total_w = n * 360 + (n - 1) * gapx
    x0 = (W - total_w) / 2
    y0 = 400
    parts = []
    for i, nd in enumerate(nodes):
        hi = " hi" if nd.get("hi") else ""
        parts.append(f'<div class="node{hi}" id="node{i}" style="left:{x0 + i * (360 + gapx):.0f}px;top:{y0}px">'
                     f'<div class="t">{esc(nd["t"])}</div>' + (f'<div class="d">{esc(nd["d"])}</div>' if nd.get("d") else "") + "</div>")
    svg = [f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080">'
           '<defs><marker id="fah" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
           f'<path d="M0,0 L10,5 L0,10 z" fill="{COL["brand_text"]}"/></marker></defs>']
    for i in range(n - 1):
        xa = x0 + i * (360 + gapx) + 360 + 16
        xb = xa + gapx - 32
        svg.append(f'<path id="fl{i}" d="M{xa:.0f},{y0 + 100} L{xb:.0f},{y0 + 100}" stroke="{COL["brand_text"]}" stroke-width="6" '
                   f'fill="none" stroke-linecap="round" marker-end="url(#fah)" stroke-dasharray="{gapx}" stroke-dashoffset="{gapx}"/>')
    svg.append("</svg>")
    head = f'<div style="position:absolute;left:0;right:0;top:170px;display:flex;justify-content:center"><div class="headline" id="fhead" style="font-size:60px">{esc(sp.get("headline", ""))}</div></div>'
    c.body.append(f'<div id="flow{st:.0f}" class="clip scene" data-start="{st:.3f}" data-duration="{du:.3f}" data-track-index="1">'
                  f'<div class="card"></div>{head}{"".join(parts)}{"".join(svg)}</div>')
    c.tw("#fhead", "fromTo", {"opacity": 1, "y": 0, "duration": 0.6, "ease": EASE["out"]}, st + 0.1, {"opacity": 0, "y": 20})
    span = max(1.0, (du - 1.2) / max(1, n))
    for i in range(n):
        at = st + 0.45 + i * span
        c.tw(f"#node{i}", "fromTo", {"opacity": 1, "y": 0, "scale": 1, "duration": 0.55, "ease": EASE["spring"]}, at, {"opacity": 0, "y": 24, "scale": 0.94})
        c.events.append({"t": at, "what": f"node{i}"})
        if i < n - 1:
            c.js.append(f'tl.to("#fl{i}", {{strokeDashoffset: 0, duration: 0.5, ease: "{EASE["soft"]}"}}, {at + span - 0.55:.3f});')


def scene_summary(c: Comp, sc: Scene, st: float, du: float) -> None:
    sp = sc.spec
    bullets = sp["bullets"]
    bl = "".join(f'<div class="bul" id="bul{i}">{BRAND["check"].format(s=58)}<span>{esc(b)}</span></div>' for i, b in enumerate(bullets))
    c.body.append(f'<div id="summary" class="clip scene" data-start="{st:.3f}" data-duration="{du:.3f}" data-track-index="1">'
                  f'<div class="card"></div><div class="center"><div style="display:flex;flex-direction:column;align-items:flex-start;gap:40px">'
                  f'<div class="sumtitle" id="sumt">{esc(sp.get("title", STR["summary"]))}</div>{bl}</div></div>'
                  f'<div style="position:absolute;left:0;right:0;bottom:170px;display:flex;justify-content:center"><div class="brand" id="send" style="position:relative;opacity:0">{BRAND["mark"].format(s=44)}{BRAND["wordmark"]}</div></div></div>')
    c.tw("#sumt", "fromTo", {"opacity": 1, "y": 0, "duration": 0.5, "ease": EASE["out"]}, st + 0.15, {"opacity": 0, "y": 16})
    for i in range(len(bullets)):
        at = sc.lines[i].start - 0.05 if i < len(sc.lines) and sp.get("bullet_per_line") else st + 0.45 + i * 0.32
        c.tw(f"#bul{i}", "fromTo", {"opacity": 1, "x": 0, "duration": 0.6, "ease": EASE["out"]}, at, {"opacity": 0, "x": -30})
        c.events.append({"t": at, "what": f"bullet{i}"})
    c.tw("#send", "to", {"opacity": 1, "duration": 0.6, "ease": EASE["soft"]}, st + du - 1.6)


# ---- Rail layout parts ------------------------------------------------------------------------------------------
CURSOR = ('<svg width="34" height="40" viewBox="0 0 34 40"><path d="M5 3.5 L5 33.5 L13 26.5 L18.5 38.5 L24 36 L18.5 24.5 L28 24.5 Z" '
          'fill="#0a0a0a" stroke="#fff" stroke-width="2.4" stroke-linejoin="round"/></svg>')


class Rail:
    """The right-hand explanation rail (numbered rows), the step progress bar, phase tags, the item tray and the cursor."""

    def __init__(self, c: Comp, script: dict, n_steps: int) -> None:
        self.c, self.n = c, n_steps
        self.zone: list[str] = []
        self.rows: list[str] = []
        self.y = 0.0
        self.tray = script.get("tray")
        self.items = [x if isinstance(x, dict) else {"t": x} for x in (self.tray or {}).get("items", [])]
        self.caps: list[str] = []
        self.cap_on: int | None = None
        self.phases: list[tuple[str, bool]] = []
        self.cur_on = False
        self.cur_xy = (FX + FW - 120, FY + FH - 90)
        self.rips: list[str] = []
        self.row_max = TRAY_Y - 30 if self.items else ZH - 40

    # progress bar + phase
    def step_open(self, t: float, k: int, phase: str | None, tone: str | None) -> None:
        self.c.tw(f"#seg{k - 1} i", "to", {"scaleX": 1, "duration": 0.5, "ease": EASE["out"]}, t)
        if k > 1:
            self.c.tw(f"#seg{k - 2} i", "to", {"opacity": 0.38, "duration": 0.3}, t)
        for i in range(1, self.n + 1):
            self.c.js.append(f'tl.set("#pgl{i}", {{opacity: {1 if i == k else 0}}}, {t:.3f});')
        if phase:
            idx = len(self.phases)
            self.phases.append((phase, tone == "before"))
            self.c.js.append(f'tl.set(".phase", {{opacity: 0}}, {t:.3f});')
            self.c.tw(f"#phase{idx}", "fromTo", {"opacity": 1, "y": 0, "duration": 0.35, "ease": EASE["out"]}, t, {"opacity": 0, "y": -8})
        self.y = 0.0
        self.rows = []

    def row(self, t: float, n: int, text: str, before: bool, end: float) -> None:
        lines = max(1, math.ceil(text_width(plain(text), 40) / 590))
        rid = self.c.uid("lr")
        y = min(self.y, self.row_max - 52 * lines)
        self.zone.append(f'<div class="lgr{" before" if before else ""}" id="{rid}" style="top:{y:.0f}px">'
                         f'<div class="lgp">{n}</div><div class="lgt">{rich(text)}</div></div>')
        self.c.tw(f"#{rid}", "fromTo", {"opacity": 1, "x": 0, "duration": 0.5, "ease": EASE["out"]}, t + 0.1, {"opacity": 0, "x": 30})
        self.c.tw(f"#{rid}", "to", {"opacity": 0, "x": -18, "duration": 0.22, "ease": "power1.in"}, end)
        self.y += 52 * lines + 26

    # tray
    def tray_html(self) -> str:
        if not self.items:
            return ""
        n = len(self.items)
        size = min(10.0, (ZW + 20) / (n * 22))
        step = size * 22
        top = 92
        parts = [f'<div class="tray" id="tray" style="top:{TRAY_Y}px">',
                 '<div class="trcap">' + "".join(f'<span id="tcp{i}">{esc(t)}</span>' for i, t in enumerate(self.caps)) + "</div>"]
        st = self.tray.get("states", {})
        for i, it in enumerate(self.items):
            x = i * step
            body = (f'<div class="no"><i>{i + 1}</i></div><div class="tt">{esc(it.get("t", ""))}</div>'
                    f'<div class="en">{esc(it.get("d", ""))}</div>'
                    '<div class="bar" style="top:13.8em;width:13em"></div><div class="bar" style="top:15.2em;width:9.6em"></div>')
            parts.append(f'<div class="it ghost" id="tg{i}" style="left:{x:.1f}px;top:{top}px;font-size:{size:.2f}px"></div>')
            chips = "".join(f'<div class="chip" id="tc{i}{k}">{BRAND["check"].format(s=18)}<span>{esc(st.get(k, ""))}</span></div>'
                            for k in ("check", "done") if st.get(k))
            parts.append(f'<div class="it" id="tc{i}" style="left:{x:.1f}px;top:{top}px;font-size:{size:.2f}px">{body}'
                         f'<div class="seal" id="ts{i}">{BRAND["check"].format(s=40)}</div>{chips}</div>')
        parts.append("</div>")
        return "".join(parts)

    def tray_show(self, t: float) -> None:
        if not self.items:
            return
        self.c.tw("#tray", "fromTo", {"opacity": 1, "y": 0, "duration": 0.6, "ease": EASE["out"]}, t, {"opacity": 0, "y": 24})
        for i in range(len(self.items)):
            self.c.tw(f"#tg{i}", "fromTo", {"opacity": 1, "y": 0, "duration": 0.5, "ease": EASE["out"]}, t + 0.08 + i * 0.08, {"opacity": 0, "y": 20})

    def tray_hide(self, t: float) -> None:
        if self.items:
            self.c.tw("#tray", "to", {"opacity": 0, "y": -14, "duration": 0.3, "ease": "power1.in"}, t)

    def tray_action(self, t: float, act: dict) -> None:
        """light: item fills in; check: seal pops + first chip; done: chip flips to the done chip, seal pulses."""
        st = self.tray.get("states", {})
        if act.get("caption"):
            i = len(self.caps)
            self.caps.append(act["caption"])
            if self.cap_on is not None:
                self.c.js.append(f'tl.set("#tcp{self.cap_on}", {{opacity: 0}}, {t:.3f});')
            self.c.tw(f"#tcp{i}", "fromTo", {"opacity": 1, "y": 0, "duration": 0.4, "ease": EASE["out"]}, t, {"opacity": 0, "y": 10})
            self.cap_on = i
        k = 0
        for i in act.get("light", []):
            self.c.tw(f"#tc{i}", "fromTo", {"opacity": 1, "y": 0, "scale": 1, "duration": 0.6, "ease": EASE["spring"]}, t + k * 0.2,
                      {"opacity": 0, "y": 26, "scale": 0.92})
            k += 1
        for i in act.get("check", []):
            self.c.tw(f"#ts{i}", "fromTo", {"opacity": 1, "scale": 1, "duration": 0.5, "ease": EASE["pop"]}, t + k * 0.2, {"opacity": 0, "scale": 0.2})
            if st.get("check"):
                self.c.tw(f"#tc{i}check", "fromTo", {"opacity": 1, "y": 0, "duration": 0.35, "ease": EASE["out"]}, t + k * 0.2 + 0.08, {"opacity": 0, "y": 8})
            k += 1
        for i in act.get("done", []):
            at = t + k * 0.2
            if st.get("check"):
                self.c.tw(f"#tc{i}check", "to", {"opacity": 0, "duration": 0.15}, at)
            if st.get("done"):
                self.c.tw(f"#tc{i}done", "fromTo", {"opacity": 1, "scale": 1, "duration": 0.4, "ease": EASE["pop"]}, at, {"opacity": 0, "scale": 1.5})
            self.c.tw(f"#ts{i}", "to", {"opacity": 1, "scale": 1.3, "duration": 0.14, "ease": "power2.out"}, at)
            self.c.tw(f"#ts{i}", "to", {"scale": 1, "duration": 0.4, "ease": EASE["spring"]}, at + 0.16)
            k += 1
        self.c.events.append({"t": t, "what": "tray"})

    # cursor
    def click(self, t_arrive: float, x: float, y: float) -> None:
        """The cursor glides to (x, y) (stage px), arriving at t_arrive, and clicks: press + ripple."""
        if not self.cur_on:
            sx, sy = self.cur_xy
            self.c.js.append(f'tl.set("#cur", {{x: {sx - 5:.1f}, y: {sy - 3.5:.1f}}}, {t_arrive - 0.75:.3f});')
            self.c.tw("#cur", "to", {"opacity": 1, "duration": 0.2, "ease": "power1.out"}, t_arrive - 0.75)
            self.cur_on = True
        self.c.tw("#cur", "to", {"x": x - 5, "y": y - 3.5, "duration": 0.6, "ease": EASE["out"]}, t_arrive - 0.6)
        rid = self.c.uid("rp")
        self.rips.append(f'<circle id="{rid}" class="rip" cx="{x:.1f}" cy="{y:.1f}" r="16" stroke-width="4"/>')
        at = t_arrive + 0.1
        self.c.js.append(f'tl.fromTo("#{rid}", {{opacity: 0.95, scale: 0.25, transformOrigin: "50% 50%"}}, '
                         f'{{opacity: 0, scale: 2.7, duration: 0.6, ease: "power2.out", immediateRender: false}}, {at:.3f});')
        self.c.tw("#curIn", "to", {"scale": 0.82, "duration": 0.07, "ease": "power2.in"}, at)
        self.c.tw("#curIn", "to", {"scale": 1, "duration": 0.22, "ease": EASE["spring"]}, at + 0.08)
        self.cur_xy = (x, y)
        self.c.events.append({"t": at, "what": "click"})

    def cursor_hide(self, t: float) -> None:
        if self.cur_on:
            self.c.tw("#cur", "to", {"opacity": 0, "duration": 0.15, "ease": "power1.in"}, t)
            self.cur_on = False

    def chrome(self) -> str:
        segs = "".join(f'<div class="seg" id="seg{i}"><i></i></div>' for i in range(self.n))
        labels = "".join(f'<span id="pgl{i}">{STR["step"].format(n=f"<b>{i}</b>", m=self.n)}</span>' for i in range(1, self.n + 1))
        phases = "".join(f'<span class="phase{" before" if b else ""}" id="phase{i}">{esc(p)}</span>' for i, (p, b) in enumerate(self.phases))
        return f'<div class="prog" id="prog">{segs}<div class="progl">{labels}</div></div>{phases}'


def pin_place(ring, texts, hard) -> tuple[list, float]:
    """A numbered pin on a free corner of the ring (stage px), inside the frame, off UI text, other pins and rings."""
    g = PIN / 2 + 9
    cx, cy = ring[0] + ring[2] / 2, ring[1] + ring[3] / 2
    cand = [("tl", ring[0] - g, ring[1] - g), ("tr", ring[0] + ring[2] + g, ring[1] - g), ("bl", ring[0] - g, ring[1] + ring[3] + g),
            ("br", ring[0] + ring[2] + g, ring[1] + ring[3] + g), ("ml", ring[0] - g - 4, cy), ("mr", ring[0] + ring[2] + g + 4, cy),
            ("mt", cx, ring[1] - g - 4), ("mb", cx, ring[1] + ring[3] + g + 4)]
    best = None
    for key, x, y in cand:
        box = [x - PIN / 2, y - PIN / 2, PIN, PIN]
        if box[0] < FX + 6 or box[1] < FY + 6 or box[0] + PIN > FX + FW - 6 or box[1] + PIN > min(FY + FH, H - 200) - 6:
            continue
        inner = [box[0] + 3, box[1] + 3, PIN - 6, PIN - 6]
        over_t = sum(inter(inner, t) for t in texts)
        over_h = sum(inter([box[0] - 4, box[1] - 4, PIN + 8, PIN + 8], o) for o in hard)
        score = over_t * 50 + over_h + (0 if len(key) == 2 and key[0] in "tb" else 30)
        if best is None or score < best[0]:
            best = (score, box, over_t)
    if best is None:  # no corner inside the frame: top-left corner, clamped
        x = min(max(FX + 6, ring[0] - PIN / 2), FX + FW - PIN - 6)
        y = min(max(FY + 6, ring[1] - PIN / 2), FY + FH - PIN - 6)
        box = [x, y, PIN, PIN]
        return box, sum(inter(box, t) for t in texts)
    return best[1], best[2]


# ---- Composition ------------------------------------------------------------------------------------------------
def build_html(script: dict, scenes: list[Scene], total: float, cap: dict | None, lang: str) -> tuple[str, dict]:
    c = Comp()
    rail_mode = script.get("layout", "classic") == "rail"
    vw, vh = (cap["viewport"]["width"], cap["viewport"]["height"]) if cap else (1280, 800)
    shots = {s["id"]: s for s in cap["shots"]} if cap else {}
    css = CSS % {**COL, "vw": vw, "vh": vh, "sub_bottom": SUB_BOTTOM, "fx": FX, "fy": FY, "fw": FW, "fh": FH,
                 "fr": W - FX - FW, "fb": H - FY - FH, "zx": ZX, "zy": ZY, "zw": ZW, "zh": ZH, "pin": PIN}
    step_scenes = [s for s in scenes if s.kind == "step"]
    n_steps = len(step_scenes)
    rail = Rail(c, script, n_steps) if rail_mode else None
    cam_fn = camera_rail if rail_mode else camera

    c.body.append(f'<div id="bg" class="clip bg" data-start="0" data-duration="{total:.3f}" data-track-index="0"></div>')
    shot_idx: dict = {}
    if step_scenes:
        used = []
        for s in step_scenes:
            if s.spec["shot"] not in shots:
                raise SystemExit(f"shot {s.spec['shot']!r} not in the capture (has {list(shots)})")
            if s.spec["shot"] not in used:
                used.append(s.spec["shot"])
        shot_idx = {sid: i for i, sid in enumerate(used)}
    ann_html: list[str] = []
    prev_cam = None
    prev_shot = None
    step_no = 0
    off = (FX, FY) if rail_mode else (0, 0)  # the window's transform is relative to its parent (the frame in rail mode)
    for sc in scenes:
        st, du = sc.start, sc.dur
        sp = sc.spec
        if sc.kind == "title":
            scene_title(c, sp, st, du)
        elif sc.kind == "before_after":
            scene_before_after(c, sc, st, du)
        elif sc.kind == "flow":
            scene_flow(c, sp, st, du)
        elif sc.kind == "summary":
            scene_summary(c, sc, st, du)
        elif sc.kind == "step":
            step_no += 1
            shot = shots[sp["shot"]]
            rects = shot["rects"]
            marks = sp.get("marks", [])
            for m in marks:
                if m["target"] not in rects:
                    raise SystemExit(f"step {step_no}: target {m['target']!r} not in shot {sp['shot']} (has {list(rects)})")
            fnames = sp.get("focus") or [m["target"] for m in marks]
            focus = None if fnames == "full" or not fnames else union([rects[f] for f in fnames])
            cam = cam_fn(focus, vw, vh, float(sp.get("zoom_max", MAX_ZOOM)))
            if prev_cam is None:
                if rail_mode:  # the frame rises with the camera already on the first focus
                    c.js.append(f'tl.set("#win", {{x: {cam[1] - off[0]:.1f}, y: {cam[2] - off[1]:.1f}, scale: {cam[0]:.4f}}}, {st:.3f});')
                    c.tw("#frame", "fromTo", {"opacity": 1, "y": 0, "scale": 1, "duration": 0.95, "ease": EASE["out"]}, st + 0.05,
                         {"opacity": 0, "y": 150, "scale": 0.97})
                    c.tw("#prog", "fromTo", {"opacity": 1, "y": 0, "duration": 0.5, "ease": EASE["out"]}, st + 0.3, {"opacity": 0, "y": -12})
                    rail.tray_show(st + 0.45)
                    cam_at, cam_d = st + 0.05, 0.95
                else:  # the window fades in, rises and zooms to the first focus in ONE eased move
                    ov = camera(None, vw, vh)
                    c.js.append(f'tl.set("#win", {{x: {ov[1]:.1f}, y: {ov[2] + 50:.1f}, scale: {ov[0]:.4f}, opacity: 0}}, {st:.3f});')
                    c.js.append(f'tl.to("#win", {{opacity: 1, duration: 0.4, ease: "{EASE["soft"]}"}}, {st + 0.05:.3f});')
                    c.tw("#hud", "fromTo", {"opacity": 1, "y": 0, "duration": 0.5, "ease": EASE["out"]}, st + 0.3, {"opacity": 0, "y": -10})
                    cam_at, cam_d = st + 0.05, 0.8
                    c.js.append(f'tl.to("#win", {{x: {cam[1]:.1f}, y: {cam[2]:.1f}, scale: {cam[0]:.4f}, duration: {cam_d}, ease: "{EASE["inout"]}"}}, {cam_at:.3f});')
            else:
                cam_at, cam_d = st, T["cam"]
                c.js.append(f'tl.to("#win", {{x: {cam[1] - off[0]:.1f}, y: {cam[2] - off[1]:.1f}, scale: {cam[0]:.4f}, duration: {cam_d}, ease: "{EASE["inout"]}"}}, {cam_at:.3f});')
            if sp["shot"] != prev_shot:
                i = shot_idx[sp["shot"]]
                c.js.append(f'tl.to("#shot-{i}", {{opacity: 1, duration: {T["fade"]}, ease: "none"}}, {cam_at + (0 if prev_shot is None else 0.15):.3f});')
                if prev_shot is not None:
                    c.js.append(f'tl.to("#shot-{shot_idx[prev_shot]}", {{opacity: 0, duration: {T["fade"]}, ease: "none"}}, {cam_at + 0.15 + T["fade"]:.3f});')
            if rail_mode:
                rail.step_open(st, step_no, sp.get("phase"), sp.get("phase_tone") or sp.get("hud"))
            else:
                c.js.append(f'tl.set("#hudtext", {{textContent: {json.dumps(STR["step"].format(n=step_no, m=n_steps))}}}, {st:.3f});')
                # `hud: before` labels a step that shows the old screen; the next step switches back to "after".
                if any(x.spec.get("hud") == "before" for x in step_scenes):
                    tag = (STR["before"], "tag before") if sp.get("hud") == "before" else (STR["after"], "tag after")
                    c.js.append(f'tl.set("#hudtag", {{textContent: {json.dumps(tag[0])}, attr: {{class: {json.dumps(tag[1])}}}}}, {st:.3f});')
            settle = cam_at + cam_d + T["mark_after_cam"]
            end = st + du - T["out"]
            boxes = []
            for m in marks:
                r = to_stage(rects[m["target"]], cam)
                pad = 10
                boxes.append([r[0] - pad, r[1] - pad, r[2] + 2 * pad, r[3] + 2 * pad])
            if boxes and sp.get("spotlight", not rail_mode):
                did = c.uid("dim")
                path = "M0,0H1920V1080H0Z " + " ".join(rrect_path(b, 16) for b in boxes)
                ann_html.append(f'<svg class="dim" id="{did}" width="1920" height="1080" viewBox="0 0 1920 1080"><path d="{path}" fill="{COL["dim"]}" fill-rule="evenodd"/></svg>')
                c.tw(f"#{did}", "fromTo", {"opacity": 1, "duration": 0.5, "ease": EASE["soft"]}, settle - 0.1, {"opacity": 0})
                c.tw(f"#{did}", "to", {"opacity": 0, "duration": T["out"], "ease": "power1.in"}, end)
            placed = []
            texts = [to_stage(t, cam) for t in shot.get("text", [])]
            texts = [t for t in texts if t[0] < W and t[0] + t[2] > 0 and t[1] < H and t[1] + t[3] > 0]
            num = 0
            for k, m in enumerate(marks):
                # The first mark lands as soon as the camera settles; later ones when their line is spoken.
                at = settle if k == 0 and not m.get("wait") else mark_time(sc, m, settle)
                b = boxes[k]
                before = m.get("tone") == "before"
                cls = " before" if before else ""
                color = COL["before"] if before else COL["brand"]
                rid = c.uid("ring")
                if m.get("shape") == "circle":
                    cx, cy, rx, ry = b[0] + b[2] / 2, b[1] + b[3] / 2, b[2] / 2 * 1.12, b[3] / 2 * 1.25
                    per = math.pi * (3 * (rx + ry) - math.sqrt((3 * rx + ry) * (rx + 3 * ry)))
                    shape = f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}"'
                else:
                    per = 2 * (b[2] + b[3])
                    shape = f'<rect x="{b[0]:.1f}" y="{b[1]:.1f}" width="{b[2]:.1f}" height="{b[3]:.1f}" rx="16"'
                ann_html.append(f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080" style="pointer-events:none">'
                                f'{shape} id="{rid}" fill="none" stroke="{color}" stroke-width="6" stroke-linecap="round" '
                                f'stroke-dasharray="{per:.0f}" stroke-dashoffset="{per:.0f}" style="filter:drop-shadow(0 0 10px {color}88)"/></svg>')
                c.tw(f"#{rid}", "to", {"strokeDashoffset": 0, "duration": T["mark_in"], "ease": EASE["out"]}, at)
                c.tw(f"#{rid}", "to", {"opacity": 0, "duration": T["out"], "ease": "power1.in"}, end)
                c.events.append({"t": at, "what": f"mark {step_no}.{k}", "end": end})
                if rail_mode:
                    if m.get("label"):  # numbered pin on the ring; the words go to the rail
                        num += 1
                        pbox, over = pin_place(b, texts, [x for j, x in enumerate(boxes) if j != k] + placed)
                        placed.append(pbox)
                        c.overlaps.append({"step": step_no, "label": f"pin {step_no}.{num} {plain(m['label'])}", "text_overlap_px": round(over)})
                        pid = c.uid("pin")
                        ann_html.append(f'<div class="pin{cls}" id="{pid}" style="left:{pbox[0]:.0f}px;top:{pbox[1]:.0f}px">{num}</div>')
                        c.tw(f"#{pid}", "fromTo", {"opacity": 1, "scale": 1, "duration": 0.45, "ease": EASE["spring"]}, at + 0.12, {"opacity": 0, "scale": 0.3})
                        c.tw(f"#{pid}", "to", {"opacity": 0, "duration": 0.18, "ease": "power1.in"}, end)
                        rail.row(at, num, m["label"], before, end)
                else:
                    # Label first, then the badge: both in free space, never over UI text, rings or each other.
                    if m.get("label"):
                        lid = c.uid("label")
                        lw = text_width(m["label"], 36) + 48
                        lh = 70
                        lx, ly, side, gap, over = place(lw, lh, b, texts, boxes + placed, m.get("side"))
                        placed.append([lx - 6, ly - 6, lw + 12, lh + 12])
                        c.overlaps.append({"step": step_no, "label": m["label"], "text_overlap_px": round(over)})
                        frm = {"right": {"opacity": 0, "x": -18}, "left": {"opacity": 0, "x": 18},
                               "above": {"opacity": 0, "y": 14}, "below": {"opacity": 0, "y": -14}}[side]
                        if gap > 44:  # far from its ring: a thin leader line keeps them together
                            x1, y1 = edge_point([lx, ly, lw, lh], b[0] + b[2] / 2, b[1] + b[3] / 2, 0)
                            x2, y2 = edge_point(b, x1, y1, 2)
                            nid = c.uid("lead")
                            ann_html.append(f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080"><line id="{nid}" x1="{x1:.1f}" y1="{y1:.1f}" '
                                            f'x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="4" stroke-linecap="round" opacity="0"/></svg>')
                            c.tw(f"#{nid}", "to", {"opacity": 1, "duration": T["label_in"], "ease": EASE["out"]}, at + 0.3)
                            c.tw(f"#{nid}", "to", {"opacity": 0, "duration": T["out"]}, end)
                        ann_html.append(f'<div class="label{cls}" id="{lid}" style="left:{lx:.0f}px;top:{ly:.0f}px">{esc(m["label"])}</div>')
                        to = {"opacity": 1, "x": 0, "y": 0, "duration": T["label_in"], "ease": EASE["out"]}
                        c.tw(f"#{lid}", "fromTo", to, at + 0.3, frm)
                        c.tw(f"#{lid}", "to", {"opacity": 0, "duration": T["out"]}, end)
                    if k == 0 and not m.get("no_badge"):
                        bid = c.uid("badge")
                        bx, by, _, _, over = place(64, 64, b, texts, boxes[1:] + placed, "left", badge=True)
                        placed.append([bx - 6, by - 6, 76, 76])
                        c.overlaps.append({"step": step_no, "label": f"badge {step_no}", "text_overlap_px": round(over)})
                        ann_html.append(f'<div class="badge" id="{bid}" style="left:{bx:.0f}px;top:{by:.0f}px">{step_no}</div>')
                        c.tw(f"#{bid}", "fromTo", {"opacity": 1, "scale": 1, "duration": T["badge_in"], "ease": EASE["spring"]}, at + 0.15, {"opacity": 0, "scale": 0.4})
                        c.tw(f"#{bid}", "to", {"opacity": 0, "duration": T["out"]}, end)
                if m.get("tap"):
                    tid = c.uid("tap")
                    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
                    ann_html.append(f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080"><circle id="{tid}" cx="{cx:.1f}" cy="{cy:.1f}" r="40" '
                                    f'fill="{COL["brand"]}" fill-opacity="0.35" stroke="#fff" stroke-width="4" opacity="0"/></svg>')
                    c.js.append(f'tl.fromTo("#{tid}", {{opacity: 0.95, scale: 0.35, transformOrigin: "50% 50%"}}, {{opacity: 0, scale: 1.35, duration: 0.75, ease: "{EASE["soft"]}", repeat: 1, repeatDelay: 0.15, immediateRender: false}}, {at + 0.5:.3f});')
                if m.get("click") and rail_mode:
                    rail.click(min(at + 0.75, end - 0.3), b[0] + b[2] / 2, b[1] + b[3] / 2)
            if rail_mode:
                rail.cursor_hide(end)
                acts = sp.get("tray") or []
                for act in ([acts] if isinstance(acts, dict) else acts):
                    li = act.get("line")
                    t_act = sc.lines[li].start if li is not None and li < len(sc.lines) else settle + 0.4
                    rail.tray_action(t_act + float(act.get("delay", 0)), act)
            # Cause -> effect: a drawn arrow from one target to another.
            for lk in sp.get("links", []):
                a = to_stage(rects[lk["from"]], cam)
                bb = to_stage(rects[lk["to"]], cam)
                x1, y1 = a[0] + a[2] / 2, a[1] + a[3] / 2
                x2, y2 = bb[0] + bb[2] / 2, bb[1] + bb[3] / 2
                x1, y1 = edge_point(a, x2, y2, 14)
                x2, y2 = edge_point(bb, x1, y1, 22)
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                dx, dy = x2 - x1, y2 - y1
                ln_ = math.hypot(dx, dy) or 1
                bend = min(140, ln_ * 0.25)
                qx, qy = mx - dy / ln_ * bend, my + dx / ln_ * bend
                length = quad_len(x1, y1, qx, qy, x2, y2)
                aid = c.uid("arrow")
                ann_html.append(f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080"><defs><marker id="{aid}h" viewBox="0 0 10 10" refX="6" refY="5" '
                                f'markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COL["brand"]}"/></marker></defs>'
                                f'<path id="{aid}" d="M{x1:.1f},{y1:.1f} Q{qx:.1f},{qy:.1f} {x2:.1f},{y2:.1f}" fill="none" stroke="{COL["brand"]}" stroke-width="7" '
                                f'stroke-linecap="round" stroke-dasharray="{length:.0f}" stroke-dashoffset="{length:.0f}" marker-end="url(#{aid}h)" opacity="0" '
                                f'style="filter:drop-shadow(0 2px 6px rgba(0,0,0,.25))"/></svg>')
                lat = (sc.lines[lk["line"]].start if "line" in lk and lk["line"] < len(sc.lines) else settle + 0.6)
                c.js.append(f'tl.set("#{aid}", {{opacity: 1}}, {lat:.3f});')
                c.tw(f"#{aid}", "to", {"strokeDashoffset": 0, "duration": 0.7, "ease": EASE["inout"]}, lat)
                c.tw(f"#{aid}", "to", {"opacity": 0, "duration": T["out"]}, end)
                c.events.append({"t": lat, "what": f"link {step_no}"})
            c.events.append({"t": cam_at, "what": f"camera {step_no}"})
            prev_cam, prev_shot = cam, sp["shot"]
    if step_scenes:
        s0, s1 = step_scenes[0].start, step_scenes[-1].start + step_scenes[-1].dur
        imgs = "".join(f'<img id="shot-{i}" src="shots/{esc(shots[sid]["file"])}" alt="">' for sid, i in shot_idx.items())
        win = f'<div id="win" class="window">{imgs}</div>'
        if rail_mode:
            rail.tray_hide(s1 - 0.4)
            cur = (f'<svg class="fill" width="1920" height="1080" viewBox="0 0 1920 1080">{"".join(rail.rips)}</svg>'
                   f'<div id="cur"><div id="curIn">{CURSOR}</div></div>')
            inner = (f'<div id="frame" class="frame">{win}</div><div id="ann" class="ann clipf">{"".join(ann_html)}{cur}</div>'
                     f'<div class="zone" id="zone">{rail.tray_html()}{"".join(rail.zone)}</div>{rail.chrome()}')
            c.tw("#zone", "to", {"opacity": 0, "duration": 0.3, "ease": "power1.in"}, s1 - 0.4)
        else:
            inner = (f'{win}<div id="ann" class="ann">{"".join(ann_html)}</div>'
                     f'<div id="hud" class="hud">{BRAND["mark"].format(s=34)}<span class="tag after" id="hudtag">{esc(STR["after"])}</span>'
                     f'<span id="hudtext">{esc(script.get("short", script["title"]))}</span></div>')
        c.body.insert(1, f'<div id="steps" class="clip scene" data-start="{s0:.3f}" data-duration="{s1 - s0:.3f}" data-track-index="2">{inner}</div>')
        c.tw("#steps", "to", {"opacity": 0, "duration": 0.35}, s1 - 0.35)
    # Subtitles: one element per line.
    subs = []
    for sc in scenes:
        for ln in sc.lines:
            sid = c.uid("sub")
            subs.append(f'<div class="subtitle" id="{sid}">{esc(ln.text)}</div>')
            c.tw(f"#{sid}", "fromTo", {"opacity": 1, "y": 0, "duration": 0.18, "ease": EASE["soft"]}, ln.start - 0.06, {"opacity": 0, "y": 8})
            c.tw(f"#{sid}", "to", {"opacity": 0, "duration": 0.12}, ln.start + ln.dur + 0.02)  # gone before the next line's
    c.body.append(f'<div id="subs" class="clip fill" data-start="0" data-duration="{total:.3f}" data-track-index="5"><div class="subrow">{"".join(subs)}</div></div>')

    doc = f"""<!doctype html>
<html lang="{esc(lang)}"><head><meta charset="UTF-8"><meta name="viewport" content="width=1920, height=1080">
<title>{esc(script['title'])}</title><script src="assets/gsap.min.js"></script>
<style>{fonts_css()}{css}</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-width="1920" data-height="1080" data-duration="{total:.3f}">
{''.join(c.body)}
</div>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
{chr(10).join(c.js)}
window.__timelines["main"] = tl;
</script></body></html>"""
    return doc, {"events": c.events, "overlaps": c.overlaps}


def inter(a, b) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


HUD_BOX = [0, 0, 440, 112]
SUB_TOP = H - 200


def place(w, h, ring, texts, hard, prefer=None, badge=False):
    """Best free spot for a w×h annotation next to `ring` (stage px): never over UI text, rings, other labels,
    the HUD or the subtitle band if any free spot exists; nearest and on the preferred side otherwise."""
    cx, cy = ring[0] + ring[2] / 2, ring[1] + ring[3] / 2
    gaps = (12, 34, 70, 120) if badge else (24, 56, 100, 160, 230)
    cands = []
    for gap in gaps:
        for d in (0, -40, 40, -85, 85, -140, 140):
            cands.append(("right", ring[0] + ring[2] + gap, cy - h / 2 + d, gap, abs(d)))
            cands.append(("left", ring[0] - gap - w, cy - h / 2 + d, gap, abs(d)))
        for x in (ring[0], ring[0] + ring[2] - w, cx - w / 2, ring[0] - 120, ring[0] + 120, ring[0] + ring[2] - w + 120, ring[0] + ring[2] - w - 120):
            cands.append(("below", x, ring[1] + ring[3] + gap, gap, abs(x - ring[0]) * 0.3))
            cands.append(("above", x, ring[1] - gap - h, gap, abs(x - ring[0]) * 0.3))
    best = None
    for side, x, y, gap, slide in cands:
        if x < 24 or x + w > W - 24 or y < 24 or y + h > SUB_TOP:
            continue
        box = [x - 6, y - 6, w + 12, h + 12]
        if inter(box, HUD_BOX) or any(inter(box, o) for o in hard):
            continue
        over = sum(inter(box, t) for t in texts)
        score = over * 60 + gap * 1.2 + slide * 0.6 + (0 if side == (prefer or side) else 45)
        if best is None or score < best[0]:
            best = (score, x, y, side, gap, over)
    if best is None:  # nothing fits on screen: fall back to just below the ring, clamped
        x = min(max(24, ring[0]), W - 24 - w)
        y = min(max(24, ring[1] + ring[3] + 20), SUB_TOP - h)
        return x, y, "below", 20, sum(inter([x, y, w, h], t) for t in texts)
    _, x, y, side, gap, over = best
    return x, y, side, gap, over


def mark_time(sc: Scene, m: dict, settle: float) -> float:
    li = int(m.get("line", 0))
    if li and li < len(sc.lines):
        return max(settle, sc.lines[li].start - 0.1)
    return settle + float(m.get("delay", 0))


def edge_point(r, tx, ty, inset):
    cx, cy = r[0] + r[2] / 2, r[1] + r[3] / 2
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (r[2] / 2 + inset) / abs(dx) if dx else float("inf")
    sy = (r[3] / 2 + inset) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def quad_len(x1, y1, qx, qy, x2, y2) -> float:
    pts = [((1 - t) ** 2 * x1 + 2 * (1 - t) * t * qx + t * t * x2, (1 - t) ** 2 * y1 + 2 * (1 - t) * t * qy + t * t * y2)
           for t in [i / 40 for i in range(41)]]
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(40)) + 2


def rrect_path(b, r) -> str:
    x, y, w, h = b
    r = min(r, w / 2, h / 2)
    return (f"M{x + r:.1f},{y:.1f}H{x + w - r:.1f}A{r},{r} 0 0 1 {x + w:.1f},{y + r:.1f}V{y + h - r:.1f}"
            f"A{r},{r} 0 0 1 {x + w - r:.1f},{y + h:.1f}H{x + r:.1f}A{r},{r} 0 0 1 {x:.1f},{y + h - r:.1f}"
            f"V{y + r:.1f}A{r},{r} 0 0 1 {x + r:.1f},{y:.1f}Z")


# ---- Audio + render ---------------------------------------------------------------------------------------------
def mix_narration(scenes: list[Scene], total: float, out: Path) -> None:
    lines = [ln for s in scenes for ln in s.lines]
    inputs, chains = [], []
    for i, ln in enumerate(lines):
        inputs += ["-i", str(ln.wav)]
        ms = int(round(ln.start * 1000))
        chains.append(f"[{i}]aresample=48000,adelay={ms}|{ms}[a{i}]")
    graph = ";".join(chains) + ";" + "".join(f"[a{i}]" for i in range(len(lines))) + \
        f"amix=inputs={len(lines)}:normalize=0:dropout_transition=0,apad=whole_dur={total:.3f},atrim=0:{total:.3f}[out]"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[out]",
                    "-ar", "48000", "-ac", "1", str(out)], check=True)


def low_priority(cmd: list[str]) -> list[str]:
    """Background priority: macOS utility QoS + nice 15 (Linux: nice 15)."""
    if shutil.which("taskpolicy"):
        return ["taskpolicy", "-c", "utility", "nice", "-n", "15", *cmd]
    return ["nice", "-n", "15", *cmd] if shutil.which("nice") else cmd


def wait_for_memory(what: str) -> None:
    """macOS: wait (up to 10 min) until memory_pressure reports >= MIN_FREE % free before a heavy step."""
    if not shutil.which("memory_pressure"):
        return
    for i in range(40):
        free = voice.free_memory_percent()
        if free >= MIN_FREE:
            return
        print(f"  [{what}] {free}% memory free (< {MIN_FREE}%): waiting ({i + 1}/40)", file=sys.stderr)
        time.sleep(15)
    raise SystemExit(f"{what}: memory stayed below {MIN_FREE}% free; nothing was started")


def hyperframes(*args: str) -> subprocess.CompletedProcess:
    wait_for_memory("hyperframes " + args[0])
    return subprocess.run(low_priority(["npx", "-y", HYPERFRAMES, *args]), capture_output=True, text=True)


# ---- Main -------------------------------------------------------------------------------------------------------
def load_scenes(script: dict) -> list[Scene]:
    return [Scene(kind=spec["type"], spec=spec, lines=[Line(t) for t in say_list(spec.get("say"))]) for spec in script["scenes"]]


def find_capture(script: dict, script_path: Path) -> Path | None:
    if not script.get("capture"):
        return None
    for base in (KIT, script_path.parent):
        p = (base / script["capture"]).resolve()
        if (p / "shots.json").exists():
            return p
    raise SystemExit(f"capture not found: {script['capture']} (looked under {KIT} and {script_path.parent})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("--out", default=str(KIT / "out"))
    ap.add_argument("--tts", default=os.environ.get("KIT_TTS", os.environ.get("PROOF_TTS", voice.DEFAULT_BACKEND)), choices=list(voice.BACKENDS))
    ap.add_argument("--quality", default="high", choices=["draft", "standard", "high"])
    ap.add_argument("--no-render", action="store_true")
    args = ap.parse_args()
    t_start = time.time()
    sp = Path(args.script).resolve()
    script = yaml.safe_load(sp.read_text(encoding="utf-8"))
    vid = script["id"]
    lang = load_theme(script.get("theme", "default"), script.get("lang"), script.get("brand"))
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    proj = KIT / "work" / vid
    shutil.rmtree(proj, ignore_errors=True)
    (proj / "shots").mkdir(parents=True)
    shutil.copytree(ASSETS, proj / "assets")
    cap = None
    cdir = find_capture(script, sp)
    if cdir:
        cap = json.loads((cdir / "shots.json").read_text())
        for s in cap["shots"]:
            shutil.copy(cdir / s["file"], proj / "shots" / s["file"])
    scenes = load_scenes(script)
    t0 = time.time()
    (out / "check").mkdir(parents=True, exist_ok=True)
    synthesize(scenes, args.tts, lang, out / "check" / f"{vid}-lines.json")
    t_tts = time.time() - t0
    total = round(lay_out(scenes), 2)
    doc, extra = build_html(script, scenes, total, cap, lang)
    (proj / "index.html").write_text(doc, encoding="utf-8")
    (proj / "hyperframes.json").write_text(json.dumps({"name": vid}))
    mix_narration(scenes, total, KIT / "work" / f"{vid}-narration.wav")
    timeline = {"id": vid, "total": total, "brand": COL["brand"], "events": extra["events"], "overlaps": extra["overlaps"],
                "scenes": [{"kind": s.kind, "start": round(s.start, 2), "dur": round(s.dur, 2),
                            "lines": [{"text": l.text, "start": round(l.start, 2), "dur": round(l.dur, 2)} for l in s.lines]} for s in scenes]}
    (proj / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{vid}] {total:.1f}s, {sum(len(s.lines) for s in scenes)} lines, tts {t_tts:.0f}s")
    if args.no_render:
        return
    t1 = time.time()
    silent = proj / "silent.mp4"
    r = hyperframes("render", str(proj), "--output", str(silent), "--quality", args.quality, "--fps", "30")
    if r.returncode or not silent.exists():
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit("render failed")
    t_render = time.time() - t1
    final = out / f"{vid}.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(silent), "-i", str(KIT / "work" / f"{vid}-narration.wav"), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", str(final)], check=True)
    # Poster: the title card at rest, without subtitles (a snapshot of the composition with the subtitle track hidden).
    poster_at = float(script.get("poster_at", next((s.start + s.dur - 0.6 for s in scenes if s.kind == "title"), 1.0)))
    html_ = (proj / "index.html").read_text(encoding="utf-8")
    (proj / "index.html").write_text(html_.replace("</style>", "#subs{opacity:0!important}</style>", 1), encoding="utf-8")
    snap = proj / "poster-snap"
    hyperframes("snapshot", str(proj), "--at", f"{poster_at:.2f}", "--no-end", "-o", str(snap))
    (proj / "index.html").write_text(html_, encoding="utf-8")
    shot_png = next(iter(sorted(snap.glob("frame-*.png"))), None)
    if shot_png:
        shutil.copy(shot_png, out / f"{vid}-poster.png")
    else:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{poster_at:.2f}", "-i", str(final), "-frames:v", "1", str(out / f"{vid}-poster.png")], check=True)
    (out / f"{vid}-blurb.txt").write_text(script.get("blurb", "").strip() + "\n", encoding="utf-8")
    import check_video
    report = check_video.check(final, proj / "timeline.json", out / "check")
    stats = {"id": vid, "seconds": total, "tts_backend": args.tts, "tts_wall_s": round(t_tts), "render_wall_s": round(t_render),
             "total_wall_s": round(time.time() - t_start), "check": report["verdict"]}
    (out / "check" / f"{vid}-stats.json").write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
