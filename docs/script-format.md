# Script format

One YAML file per video. The kit times everything from the real length of each spoken line, so you never write
seconds. Keep every spoken line short (1–4 s). Quote a line that has a comma when it sits in a `[flow, list]`:
YAML splits `[It is done, with a date.]` into two lines.

```yaml
id: tiny-tasks                     # file names: out/<id>.mp4, -poster.png, -blurb.txt, check/<id>*.json
capture: examples/tiny-tasks/capture   # folder with shots.json + the PNGs (path from the kit root or the script)
lang: en                           # narration + on-screen words (theme strings) + Whisper check language
theme: default                     # theme/<name>.yaml
brand: Tiny Tasks                  # the name in the wordmark (overrides the theme's)
layout: rail                       # rail (recommended) | classic
title: Add a task in two taps
short: Add a task                  # classic layout: the HUD text
blurb: |                           # 2–3 lines for a release note or email, written to out/<id>-blurb.txt
  ...
poster_at: 3.2                     # optional: poster frame in seconds (default: the title card at rest)
tray: ...                          # optional, rail layout: see "Item tray"
scenes: [...]
```

## Scenes

Every scene takes `say:` (one line or a list); the scene lasts as long as its lines plus a breath. `hold: 1.0`
adds time at the end, `pre: 0.5` before the first line.

| `type` | What it shows | Keys |
| --- | --- | --- |
| `title` | kicker pill, headline rising word by word, sub line, brand mark | `kicker`, `headline`, `sub` |
| `before_after` | "Before" headline, messy pills drop in; on line `after_line` they dissolve and the "After" panel wipes in with one tidy chip | `before`, `items`, `after`, `tidy`, `after_line` (default 1) |
| `step` | one screenshot of the app; the camera eases to `focus`; marks draw on as lines are spoken | see below |
| `flow` | small diagram: nodes appear in turn, arrows draw between them | `headline`, `nodes: [{t, d, hi}]` |
| `summary` | 1–3 check bullets, then the brand mark | `title`, `bullets`, `bullet_per_line: true` |

A good story: `title` (the benefit in one line) → `before_after` → 3–7 `step`s → `summary`.

## Step

```yaml
- type: step
  shot: dialog                 # shot id from the capture
  focus: [dialog]              # rect names to frame; default: the marks; "full" = whole window
  zoom_max: 2.2
  phase: Add                   # rail: phase tag, top right (phase_tone: before = orange)
  say: [Type what needs doing., Then pick a day.]
  marks:
    - {target: title, label: Type the task}
    - {target: days, label: Pick a due date, line: 1}
    - {target: save, label: "Press **Save**", click: true, line: 1}
  links:
    - {from: year, to: code, line: 1}   # a drawn arrow, cause -> effect
  tray: {light: [2], caption: Added}     # rail: see "Item tray"
```

Mark keys: `target` (rect name), `label`, `line` (appears when that spoken line starts; the first mark lands as the
camera settles), `click` (rail: the cursor glides in and clicks), `tap` (a pulse on the target), `tone: before`
(orange: the old way), `shape: circle`, `delay`, `wait`. Classic only: `side` (label side preference),
`no_badge`. Step keys: `spotlight` (dim everything but the marks; default on in classic, off in rail),
`hud: before` (classic: the HUD tag reads "Before").

## Rail layout (`layout: rail`)

The motion system the house standard uses. Every piece is generated from the script; nothing is hand-timed.

- **No text over the interface (pin layout).** The app sits in a clipped frame on the left. A mark draws a ring on
  its target and a numbered pin on a free corner of the ring: the pin is placed off every piece of interface text
  (the capture records their boxes), off other pins and off other rings. The label goes to the rail on the right as
  row *n*, so the words never cover the screen. `**bold**` in a label is set in the brand colour.
- **Numbered explanation rail.** Rows slide in when their mark appears and leave together before the camera moves.
- **Step progress bar.** Top left: one segment per step, filled as each step opens, plus "Step n of m" (theme
  string). `phase:` adds a tag top right that names the stage of the task (e.g. *Choose → Review → Done*).
- **Cursor-driven clicks.** `click: true` on a mark: the cursor glides to the target as the ring draws, presses
  (the arrow dips) and a ripple spreads. Put the click on the step's last spoken line and let the next step's shot
  be the screen that click opens: the cut answers the click.
- **Item tray.** A running tally under the rail: one card per item the feature makes or touches. Cards light up as
  they are added, get a check seal when they are checked, and flip their chip when they are done. It tells the
  story's progress without words over the app.

### Item tray

```yaml
tray:                                   # script level: the cards
  items: [{t: Call the printer, d: Wed}, {t: Send the invoice, d: Thu}, {t: Book the venue, d: Fri}]
  states: {check: Has a due date, done: Saved}   # chip text for each state (either may be left out)
scenes:
  - type: step
    ...
    tray: {light: [0, 1], caption: This week}                  # one action, as the camera settles
  - type: step
    ...
    tray: [{line: 0, light: [2], caption: Added}, {line: 1, check: [2]}, {line: 1, delay: 0.6, done: [0, 1, 2]}]
```

An action holds any of `light`, `check`, `done` (item indices, staggered 0.2 s), an optional `caption` above the
cards, and when it happens: `line` (that spoken line starts) plus `delay`. Up to 3 cards keep full size; more
shrink to fit.

## Capture

`capture/shot.ts` is the contract: drive your app with Bun.WebView (or any browser that can evaluate JS), and at
each state call `rec.shot(view, "<shot id>", { name: "<JS expression returning an Element>" })`. It saves a clean
PNG (no rings or captions: the kit adds them), the rect of every target, and the box of every visible piece of
interface text (so labels and pins can keep off it). Helpers: `Smallest(["text", ...])` (the smallest element that
contains every text), `Union(expr, expr)` (one box around several elements). See `examples/tiny-tasks/capture.ts`.
Use synthetic data only: the PNGs go into the video.

## Checks (every build)

- `check/<id>.json` + `check/<id>-1fps.png`: one frame per second. Every step shows an annotation (brand-colour
  pixels), no run of 2 s or more inside a step without one, no stretch over 3 s without narration or a visible
  change, no label/badge/pin over interface text. Verdict `PASS` or `FIX`.
- `check/<id>-lines.json`: Whisper reads every narration line back; a line under 0.62 similarity is regenerated
  (2 tries). Skipped with a warning when Whisper is not installed.
- Layout only, no voice: `./make-video scripts/<id>.yaml --tts fake --no-render`, then
  `(cd work/<id> && npx -y hyperframes@0.10.15 snapshot . --at 5,12,20 --no-end -o snaps)` and look at the frames.
