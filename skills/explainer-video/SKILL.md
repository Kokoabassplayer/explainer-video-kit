---
name: explainer-video
description: Make a narrated, annotated product explainer video of a feature (rings, numbered pins, cursor clicks, motion, one fixed narrator voice, self-checked at 1 fps) from screenshots of the app and a short YAML script. Use when the user asks for a feature video, a demo or walkthrough video of an app, a release-note video, or a how-to video of a screen.
---

# Explainer video

The kit is this repository (`make-video`, `kit/`, `docs/script-format.md`). If it is not on this machine:
`git clone --recursive https://github.com/Kokoabassplayer/explainer-video-kit && cd explainer-video-kit && ./setup.sh`.

## Steps

1. **Story.** From the feature, write the benefit in one line, the old way vs the new way, and the 3–7 things the
   user does, in order. Done when each step is one screen and one or two short spoken lines.
2. **Capture.** Drive the app in its own test or demo build with synthetic data (never a real account), light
   theme, 1280×800, DPR 2. Copy `examples/tiny-tasks/capture.ts`: one `rec.shot()` per screen, one named target
   per thing you will mark. Done when `shots.json` lists every target (its `missing` is empty).
3. **Script.** Copy `scripts/tiny-tasks.yaml` to `scripts/<id>.yaml`; keys in `docs/script-format.md`. Use
   `layout: rail`; `title` → `before_after` → `step`s → `summary`; `click: true` on the mark the user presses;
   a `tray` when the feature makes or changes items. Lines 1–4 s, quoted when they hold a comma.
4. **Layout pass.** `./make-video scripts/<id>.yaml --tts fake --no-render`, then
   `(cd work/<id> && npx -y hyperframes@0.10.15 snapshot . --at <a mid-step second per step> --no-end -o snaps)`
   and look at `snaps/contact-sheet.jpg`. Done when every ring sits on its target, nothing is cut off, and the
   rail rows read in order.
5. **Voice.** Needs `voice/ref.wav` + `voice/ref.txt` (the exact words). The user's own 10–20 s recording, or a voice
   they own the rights to; with none, `tools/design-voice.py "<description>" --text "<one sentence>"` makes one.
   Never clone a person without their consent.
6. **Build.** `./make-video scripts/<id>.yaml`. The voice runs on Kaggle's free GPU, then Colab, then this computer
   only if memory allows (`--tts kaggle|colab|local|space` forces one). Done when the build prints
   `"check": "PASS"`. On `FIX`, read `out/check/<id>.json`, fix the script (focus, `line:`, `hold:`), rebuild.
7. **Hand over** `out/<id>.mp4`, `out/<id>-poster.png` and the text of `out/<id>-blurb.txt`, with the check
   verdict and `out/check/<id>-1fps.png`.

## Rules

- One render at a time; renders run at background priority and wait for 30 % free memory (`KIT_MIN_FREE`).
- The video goes out to people: screenshots hold synthetic data only, and the blurb promises only what the steps show.
