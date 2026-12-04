#!/bin/sh
# One-time setup: Python env for the kit, the clean-voice tool (voice generation + clean chain), and the
# DeepFilterNet binary (downloaded by clean-voice and checked against its pinned SHA-256).
#   ./setup.sh
set -e
kit=$(cd "$(dirname "$0")" && pwd)
cd "$kit"
CLEAN_VOICE_URL=https://github.com/Kokoabassplayer/clean-voice.git
CLEAN_VOICE_REV=c7a8fe6a780da3dce9baf7c05484ed04c03bb135   # pinned; bump on purpose

need() { command -v "$1" >/dev/null 2>&1 || { echo "missing: $1 ($2)" >&2; exit 2; }; }
need ffmpeg "macOS: brew install ffmpeg; Ubuntu: sudo apt install ffmpeg"
need npx "install Node.js 22+ (HyperFrames renders with it)"
need git "install git"

# 1. Python env (PyYAML + NumPy are all the kit itself needs)
if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then uv venv -q .venv && uv pip install -q --python .venv/bin/python pyyaml numpy
  else python3 -m venv .venv && .venv/bin/pip install -q pyyaml numpy; fi
fi

# 2. clean-voice at the pinned commit (a git submodule in this repo; a plain clone otherwise)
if [ -f .gitmodules ] && git rev-parse --git-dir >/dev/null 2>&1; then
  git submodule update --init vendor/clean-voice
fi
if [ ! -f vendor/clean-voice/scripts/narrate.py ]; then
  git clone -q "$CLEAN_VOICE_URL" vendor/clean-voice
  git -C vendor/clean-voice checkout -q "$CLEAN_VOICE_REV"
fi

# 3. deep-filter (official v0.5.6 release binary, SHA-256 pinned in clean-voice) -> bin/deep-filter
df=$(.venv/bin/python -c "import sys; sys.path.insert(0, 'vendor/clean-voice/scripts'); import clean_voice; print(clean_voice.deep_filter())")
mkdir -p bin
[ -e bin/deep-filter ] || ln -s "$df" bin/deep-filter   # an existing binary is left alone
echo "deep-filter: $df (checksum verified)"

# 4. optional extras
command -v whisper >/dev/null 2>&1 || echo "optional: pipx install openai-whisper  (reads every narration line back; skipped without it)"
command -v kaggle >/dev/null 2>&1 || echo "optional: uv tool install kaggle && kaggle auth login  (free T4 for the voice)"
command -v colab >/dev/null 2>&1 || echo "optional: uv tool install google-colab-cli && colab usage  (Colab GPU for the voice)"
echo "ready: ./make-video scripts/tiny-tasks.yaml --tts fake --no-render"
