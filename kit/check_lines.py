"""ASR round-trip of narration lines: local Whisper (turbo) reads every cleaned line back and compares it with
the script text. A line scoring below the threshold (or with extra audio after the text) is reported so the build
can regenerate it with another seed.

    check_lines.py out.json "text1=path1.wav" "text2=path2.wav" ...
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

THRESHOLD = 0.62
# Whisper's usual Thai spelling slips; normalise both sides before comparing.
SWAP = [("ทาเบียร", "ทะเบียน"), ("ทะเบียร", "ทะเบียน"), ("ๆ", ""), ("ชิต", "ชีต"), ("ชีท", "ชีต")]


def norm(s: str) -> str:
    s = s.lower()
    for a, b in SWAP:
        s = s.replace(a, b)
    return re.sub(r"[\s\.,!?\"'“”…·\-–—:;()]", "", s)


def score(want: str, got: str) -> float:
    return difflib.SequenceMatcher(None, norm(want), norm(got)).ratio()


def run(pairs: list[tuple[str, Path]], lang: str = "th") -> list[dict] | None:
    """None when Whisper is not installed (the check is skipped, with a warning)."""
    if not shutil.which("whisper"):
        print("  ! whisper not installed: narration read-back check skipped (pipx install openai-whisper)", file=sys.stderr)
        return None
    nice = ["taskpolicy", "-c", "utility", "nice", "-n", "15"] if shutil.which("taskpolicy") else ["nice", "-n", "15"]
    with tempfile.TemporaryDirectory() as td:
        files = []
        for i, (_, p) in enumerate(pairs):
            f = Path(td) / f"l{i:03d}.wav"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(p), "-ac", "1", "-ar", "16000", str(f)], check=True)
            files.append(f)
        subprocess.run([*nice, "whisper", *map(str, files), "--model", "turbo", "--language", lang, "--output_format", "json",
                        "--output_dir", td, "--fp16", "False", "--condition_on_previous_text", "False"],
                       capture_output=True, text=True, check=True)
        out = []
        for i, (text, p) in enumerate(pairs):
            got = json.loads((Path(td) / f"l{i:03d}.json").read_text())["text"].strip()
            sc = score(text, got)
            out.append({"text": text, "heard": got, "score": round(sc, 2), "ok": sc >= THRESHOLD, "wav": str(p)})
        return out


if __name__ == "__main__":
    pairs = [(a.split("=", 1)[0], Path(a.split("=", 1)[1])) for a in sys.argv[2:]]
    res = run(pairs)
    Path(sys.argv[1]).write_text(json.dumps(res, ensure_ascii=False, indent=2))
    for r in res:
        print(("ok " if r["ok"] else "BAD"), f'{r["score"]:.2f}', r["text"], "→", r["heard"])
