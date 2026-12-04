"""Speaker-consistency check: ECAPA speaker embeddings (SpeechBrain, VoxCeleb) + cosine similarity.

Usage: check_voice.py a.wav b.wav ... [--baseline other-voice.wav ...]
Prints similarity of every line to voice/ref.wav and to each other. Same speaker on ECAPA is
typically > 0.6; different speakers are typically < 0.4. Baseline files (a known different voice)
show the gap.
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path

import torch
import soundfile as sf
import torchaudio
from speechbrain.inference.speaker import EncoderClassifier

KIT = Path(__file__).resolve().parent.parent
REF = KIT / "voice" / "ref.wav"
SAME = 0.6


def embed(model, path: Path) -> torch.Tensor:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    wav = torch.from_numpy(data.T.copy())
    wav = torchaudio.functional.resample(wav.mean(0, keepdim=True), sr, 16000)
    return model.encode_batch(wav).squeeze()


def main(argv: list[str]) -> int:
    base = argv.index("--baseline") if "--baseline" in argv else len(argv)
    lines, baseline = [Path(p) for p in argv[:base]], [Path(p) for p in argv[base + 1:]]
    model = EncoderClassifier.from_hparams(source="speechbrain/spkrec-ecapa-voxceleb",
                                           savedir=str(KIT / "cache" / "ecapa"), run_opts={"device": "cpu"})
    cos = torch.nn.CosineSimilarity(dim=0)
    ref = embed(model, REF)
    embs = {p: embed(model, p) for p in lines + baseline}
    worst = 1.0
    print("vs reference:")
    for p in lines:
        s = float(cos(ref, embs[p]))
        worst = min(worst, s)
        print(f"  {s:.3f}  {p.name}")
    print("line vs line:")
    for a, b in itertools.combinations(lines, 2):
        s = float(cos(embs[a], embs[b]))
        worst = min(worst, s)
        print(f"  {s:.3f}  {a.name} ~ {b.name}")
    for p in baseline:
        print(f"baseline (different voice) vs reference: {float(cos(ref, embs[p])):.3f}  {p.name}")
    verdict = "SAME SPEAKER" if worst >= SAME else "CHECK: below threshold"
    print(f"worst={worst:.3f} threshold={SAME} -> {verdict}")
    return 0 if worst >= SAME else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
