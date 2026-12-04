"""No recording of a narrator? Design one: VoxCPM2 makes a voice from a description, then the clean-voice chain cleans it.

    .venv/bin/python tools/design-voice.py "A calm, warm adult narrator, clear and friendly" \
        --text "Hi. In this short video I will show you, step by step, how the new feature works."

Writes voice/ref.wav (cleaned) and voice/ref.txt (its exact words): every narration line is then cloned from it,
so the whole video keeps that one voice. Runs on Kaggle's free T4 through clean-voice's own Kaggle runner (the
private notebook is deleted as soon as the result is downloaded). Re-run with another --seed for another take.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "vendor" / "clean-voice" / "scripts"))
import clean_voice  # noqa: E402
import narrate  # noqa: E402

JOB = r'''# explainer-video-kit voice design {jid}: VoxCPM2 voice from a description (no reference audio).
import json, subprocess, sys, zipfile
from pathlib import Path
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "voxcpm==2.0.3", "soundfile"], check=True)
import soundfile as sf
from voxcpm import VoxCPM
model = VoxCPM.from_pretrained("openbmb/VoxCPM2", load_denoiser=False, optimize=False)
spec = json.loads({spec!r})
text = "(" + spec["description"] + ")" + spec["text"]
try:
    wav = model.generate(text=text, cfg_value=2.0, inference_timesteps=10, seed=spec["seed"])
except TypeError:  # a voxcpm without the seed argument
    wav = model.generate(text=text, cfg_value=2.0, inference_timesteps=10)
sf.write("/tmp/design.wav", wav, model.tts_model.sample_rate)
Path("/tmp/report.json").write_text(json.dumps({{"lines": [], "seconds": len(wav) / model.tts_model.sample_rate}}))
with zipfile.ZipFile("/kaggle/working/clean-voice-{jid}.zip", "w") as z:
    z.write("/tmp/design.wav", "design.wav")
    z.write("/tmp/report.json", "report.json")
print("DONE")
'''


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("description", help='the voice, in words: "A calm, warm adult narrator, clear and friendly"')
    ap.add_argument("--text", required=True, help="what the reference says: one or two sentences, 8-15 s spoken")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=KIT / "voice")
    ap.add_argument("--wait", type=int, default=45, help="minutes to wait for Kaggle")
    a = ap.parse_args()
    jid = secrets.token_hex(3)
    spec = json.dumps({"description": a.description, "text": a.text, "seed": a.seed})
    narrate.bundle = lambda job, jid_, backend: JOB.format(jid=jid_, spec=spec)  # reuse clean-voice's Kaggle runner
    with tempfile.TemporaryDirectory(prefix="design-voice-") as td:
        job, got = Path(td) / "job", Path(td) / "out"
        job.mkdir()
        narrate.run_kaggle(job, got, jid, a.wait)
        a.out.mkdir(parents=True, exist_ok=True)
        rep = clean_voice.clean(got / "design.wav", a.out / "ref.wav", Path(td) / "work")
    (a.out / "ref.txt").write_text(a.text.strip() + "\n", encoding="utf-8")
    print(f"voice/ref.wav: {rep['seconds']:.2f} s at {rep['lufs']:.1f} LUFS; voice/ref.txt: {a.text.strip()}")
    print("Listen to it before you use it; re-run with --seed N for another take.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
