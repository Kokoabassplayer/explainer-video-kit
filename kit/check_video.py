"""Self-check of a rendered video, 1 frame per second.

1. Every step scene shows a visible annotation (ring/badge/pin pixels in the theme's brand colour), and no run of >= 2 s inside
   a step is unannotated (the camera move between steps is the only allowed gap, ~1.5 s).
2. No dead air: a gap of more than 3 s without narration must contain a visible change (scene, mark, bullet).
3. A contact sheet (1 fps) for a human glance.
Writes check/<id>.json and check/<id>-1fps.png. Returns the report.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

BRAND = np.array([0x3E, 0xE6, 0xB0], dtype=np.int16)
SW, SH = 480, 270


def frames(video: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(video), "-vf", f"fps=1,scale={SW}:{SH}", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, SH, SW, 3)


def brand_pixels(img: np.ndarray) -> int:
    d = np.abs(img.astype(np.int16) - BRAND).sum(axis=2)
    return int((d < 70).sum())


def runs(seconds: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for s in seconds:
        if out and s == out[-1][1] + 1:
            out[-1][1] = s
        else:
            out.append([s, s])
    return out


def check(video: Path, timeline_path: Path, out_dir: Path) -> dict:
    tl = json.loads(timeline_path.read_text())
    vid = tl["id"]
    global BRAND
    if tl.get("brand"):  # the theme's annotation colour
        h = tl["brand"].lstrip("#")
        BRAND = np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.int16)
    out_dir.mkdir(parents=True, exist_ok=True)
    fr = frames(video)
    # ffmpeg fps=1 samples the frame nearest t = i + 0.5 (centre of each second)
    per = []
    for i, img in enumerate(fr):
        t = i + 0.5
        scene = next((s for s in tl["scenes"] if s["start"] <= t < s["start"] + s["dur"]), tl["scenes"][-1])
        px = brand_pixels(img)
        per.append({"s": i, "scene": scene["kind"], "brand_px": px, "annotated": scene["kind"] != "step" or px >= 60})
    steps = [s for s in tl["scenes"] if s["kind"] == "step"]
    step_report = []
    for k, s in enumerate(steps, 1):
        secs = [p for p in per if s["start"] <= p["s"] + 0.5 < s["start"] + s["dur"]]
        step_report.append({"step": k, "from": s["start"], "to": round(s["start"] + s["dur"], 2),
                            "annotated_seconds": sum(p["annotated"] for p in secs), "seconds": len(secs)})
    bare = runs([p["s"] for p in per if not p["annotated"]])
    long_bare = [r for r in bare if r[1] - r[0] + 1 >= 2]
    steps_without = [r["step"] for r in step_report if r["annotated_seconds"] == 0]
    # dead air
    spans = sorted((l["start"], l["start"] + l["dur"]) for s in tl["scenes"] for l in s["lines"])
    gaps, cur = [], 0.0
    for a, b in spans:
        if a - cur > 3:
            gaps.append([round(cur, 2), round(a, 2)])
        cur = max(cur, b)
    if tl["total"] - cur > 3:
        gaps.append([round(cur, 2), tl["total"]])
    ev = [e["t"] for e in tl["events"]] + [s["start"] for s in tl["scenes"]]
    dead = [g for g in gaps if not any(g[0] < t < g[1] and t - g[0] <= 3 and g[1] - t <= 3 for t in ev)]
    # Labels/badges over UI text (geometry from the capture's text boxes at each step's camera).
    over_text = [o for o in tl.get("overlaps", []) if o["text_overlap_px"] > 0]
    verdict = "PASS" if not long_bare and not steps_without and not dead and not over_text else "FIX"
    report = {"id": vid, "seconds": len(per), "verdict": verdict, "steps": step_report,
              "unannotated_runs": [f"{a}-{b + 1}s" for a, b in bare], "unannotated_runs_2s_plus": [f"{a}-{b + 1}s" for a, b in long_bare],
              "steps_without_annotation": steps_without, "silent_gaps_over_3s": gaps, "dead_air": dead,
              "labels_checked": len(tl.get("overlaps", [])), "labels_over_text": over_text}
    (out_dir / f"{vid}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    cols = 8
    rows = (len(fr) + cols - 1) // cols
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video), "-vf", f"fps=1,scale=320:180,tile={cols}x{rows}:padding=4:color=white",
                    "-frames:v", "1", str(out_dir / f"{vid}-1fps.png")], check=True)
    print(json.dumps({k: report[k] for k in ("id", "verdict", "unannotated_runs", "steps_without_annotation", "dead_air", "labels_checked", "labels_over_text")}, ensure_ascii=False))
    return report


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
