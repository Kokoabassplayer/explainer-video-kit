"""Fixed-narrator TTS: every line is cloned from voice/ref.wav (+ its exact transcript voice/ref.txt) by VoxCPM2 and
cleaned by the clean-voice chain (48 kHz mono -> DeepFilterNet 0.5.6 -> two-pass loudnorm -16 LUFS / -1 dBTP -> trim).

Generation and cleaning are not done here: they are the clean-voice tool by Nuttapong Buttprom
(https://github.com/Kokoabassplayer/clean-voice, vendored at vendor/clean-voice), called as
`narrate.py run --backend <name>`. This file only picks the backend, caches lines and maps them back to the script.

Backends (best first; `auto` tries them in this order and moves on when one is not ready or fails):
  kaggle   Kaggle's free T4, headless (kaggle CLI signed in)
  colab    Colab GPU with compute units, headless (colab CLI signed in)
  local    this computer's CPU (clean-voice `mac-cpu` / `cpu`): only when enough memory is free
  space    the free Hugging Face Space (slow queue; lines over ~8 s are cut)
  fake     silence sized like speech, for layout work (no voice at all)
Lines are cached by sha1(reference + transcript + text): a re-run, or a script that reuses a line, costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
REF_WAV = Path(os.environ.get("KIT_REF_WAV", KIT / "voice" / "ref.wav"))
REF_TEXT = Path(os.environ.get("KIT_REF_TEXT", KIT / "voice" / "ref.txt"))
CLEAN_VOICE = Path(os.environ.get("CLEAN_VOICE_DIR", KIT / "vendor" / "clean-voice"))
NARRATE = CLEAN_VOICE / "scripts" / "narrate.py"
CACHE = KIT / "cache" / "tts"
LOG = KIT / "cache" / "tts-log.jsonl"
BACKENDS = ("auto", "kaggle", "colab", "local", "space", "fake")
AUTO_ORDER = ("kaggle", "colab", "local", "space")
_cfg = KIT / "voice" / "backend.txt"
DEFAULT_BACKEND = _cfg.read_text().strip() if _cfg.exists() else "auto"
if DEFAULT_BACKEND not in BACKENDS:
    DEFAULT_BACKEND = "auto"
# Local generation loads an ~8 GB model: only when this much memory is free (macOS memory_pressure).
MIN_FREE_LOCAL = int(os.environ.get("KIT_TTS_MIN_FREE", "45"))
# Older cache files were tagged by backend; the voice is the same model and reference, so any of them is reused.
OLD_TAGS = ("local", "space")


def free_memory_percent() -> int:
    if not shutil.which("memory_pressure"):
        return 100
    out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
    m = re.search(r"free percentage: (\d+)%", out)
    return int(m.group(1)) if m else 0


def run(cmd: list) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, check=True)


def duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).stdout
    return float(out.strip())


def _ref() -> tuple[str, str]:
    if not REF_WAV.exists() or not REF_TEXT.exists():
        raise SystemExit(f"no narrator voice: put a 10-20 s recording at {REF_WAV} and its exact words in {REF_TEXT} "
                         "(see README: Voice)")
    return hashlib.sha1(REF_WAV.read_bytes()).hexdigest(), REF_TEXT.read_text(encoding="utf-8").strip()


def key(text: str, tag: str = "") -> str:
    ref, prompt = _ref()
    t = "" if tag in ("", "space") else f"{tag}\n"
    return hashlib.sha1(f"{t}{ref}\n{prompt}\n{text.strip()}".encode()).hexdigest()[:16]


def cached(text: str) -> Path | None:
    for tag in ("voxcpm2", *OLD_TAGS):
        p = CACHE / f"{key(text, tag)}.wav"
        if p.exists():
            return p
    return None


def _log(rec: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def ready(backend: str) -> str | None:
    """None when the backend can run now, else the reason it cannot."""
    if not NARRATE.exists():
        return f"clean-voice is missing at {CLEAN_VOICE} (run ./setup.sh)"
    if backend == "kaggle":
        if not shutil.which("kaggle"):
            return "kaggle CLI not installed (uv tool install kaggle)"
        cfg = [Path.home() / ".kaggle" / "kaggle.json", Path.home() / ".config" / "kaggle" / "kaggle.json",
               Path.home() / ".kaggle" / "access_token"]
        if not (os.environ.get("KAGGLE_USERNAME") or any(p.exists() for p in cfg)):
            r = subprocess.run(["kaggle", "config", "view"], capture_output=True, text=True)
            if "username" not in (r.stdout or ""):
                return "kaggle CLI not signed in (kaggle auth login)"
    elif backend == "colab":
        if not shutil.which("colab"):
            return "colab CLI not installed (uv tool install google-colab-cli)"
        r = subprocess.run(["colab", "usage"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        if r.returncode:
            return "colab CLI not signed in or no compute units"
    elif backend == "local":
        free = free_memory_percent()
        if free < MIN_FREE_LOCAL:
            return f"only {free}% memory free (< {MIN_FREE_LOCAL}%): the local model needs ~8 GB"
    return None


def narrate(texts: list[str], backend: str) -> dict[str, Path]:
    """One clean-voice run for every uncached line; cleaned wavs land in the cache."""
    cv = {"local": "mac-cpu" if platform.system() == "Darwin" and platform.machine() == "arm64" else "cpu"}.get(backend, backend)
    with tempfile.TemporaryDirectory(prefix="kit-tts-") as td:
        lines = Path(td) / "lines.txt"
        lines.write_text("\n".join(t.replace("\n", " ") for t in texts) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        cmd = [sys.executable, str(NARRATE), "run", "--ref", str(REF_WAV), "--ref-text", str(REF_TEXT),
               "--lines", str(lines), "--out", str(out), "--backend", cv]
        env = dict(os.environ)
        if backend == "local":
            cmd = ["taskpolicy", "-c", "utility", "nice", "-n", "15", *cmd] if shutil.which("taskpolicy") else ["nice", "-n", "15", *cmd]
            local_py = KIT / ".venv-local" / "bin" / "python"
            if local_py.exists() and "CLEAN_VOICE_PYTHON" not in env:
                env["CLEAN_VOICE_PYTHON"] = str(local_py)  # a model env that is already built
        t0 = time.time()
        print(f"  tts: {len(texts)} line(s) on {backend} via clean-voice ...", flush=True)
        r = subprocess.run(cmd, text=True, stdin=subprocess.DEVNULL, env=env, capture_output=True)
        sys.stderr.write((r.stdout or "")[-2500:])
        report = out / "report.json"
        if not report.exists():
            raise RuntimeError(f"clean-voice ({cv}) produced no result: {(r.stdout + r.stderr)[-800:]}")
        rep = json.loads(report.read_text(encoding="utf-8"))
        if len(rep["lines"]) != len(texts):
            raise RuntimeError(f"clean-voice returned {len(rep['lines'])} lines for {len(texts)}")
        got = {}
        for row in rep["lines"]:
            text = texts[row["line"] - 1]
            dst = CACHE / f"{key(text, 'voxcpm2')}.wav"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(out / row["file"], dst)
            got[text] = dst
            _log({"text": text, "backend": backend, "seconds": row.get("seconds"), "lufs": row.get("lufs"),
                  "generate_seconds": row.get("generate_seconds"), "ok": True})
        _log({"backend": backend, "batch": len(texts), "wall": round(time.time() - t0, 1), "hardware": rep.get("hardware")})
        missing = [t for t in texts if t not in got]
        if missing:
            raise RuntimeError(f"clean-voice returned {len(got)} of {len(texts)} lines")
        return got


def speak_many(texts: list[str], backend: str = DEFAULT_BACKEND) -> dict[str, Path]:
    """Every line in the fixed voice: cached lines are reused, the rest go to ONE clean-voice run."""
    uniq = list(dict.fromkeys(texts))
    if backend == "fake":  # layout iteration only: silence sized like speech (~0.085 s per character)
        out = {}
        for t in uniq:
            f = CACHE / "fake" / f"{hashlib.sha1(t.encode()).hexdigest()[:16]}.wav"
            f.parent.mkdir(parents=True, exist_ok=True)
            if not f.exists():
                run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", f"{0.6 + 0.085 * len(t):.2f}", str(f)])
            out[t] = f
        return out
    paths = {t: p for t in uniq if (p := cached(t))}
    todo = [t for t in uniq if t not in paths]
    if not todo:
        return paths
    order = AUTO_ORDER if backend == "auto" else (backend,)
    errors = []
    for b in order:
        why = ready(b)
        if why:
            errors.append(f"{b}: {why}")
            print(f"  tts: skip {b}: {why}", file=sys.stderr)
            continue
        try:
            paths.update(narrate(todo, b))
            return paths
        except Exception as e:  # noqa: BLE001 - try the next backend
            errors.append(f"{b}: {str(e)[:300]}")
            print(f"  ! tts on {b} failed: {str(e)[:300]}", file=sys.stderr)
    raise SystemExit("no TTS backend could make the narration:\n  " + "\n  ".join(errors))


if __name__ == "__main__":
    for line, p in speak_many(sys.argv[1:]).items():
        print(f"{duration(p):5.2f}s  {p}  {line}")
