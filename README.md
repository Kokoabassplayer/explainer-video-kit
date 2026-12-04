# explainer-video-kit

Turn a few screenshots of your app and a short YAML script into a narrated, annotated, motion-designed feature
video: the camera eases to each control, a ring draws on it, a numbered pin explains it in a rail beside the app,
a cursor clicks, a progress bar counts the steps, and one fixed narrator voice reads every line. Every build checks
itself frame by frame. Also an agent skill: tell your agent *"make a feature video of X"*.

[ภาษาไทยอยู่ด้านล่าง](#ภาษาไทย)

[![Demo video: Tiny Tasks, "Add a task in two taps" (30 s)](docs/demo-poster.png)](https://github.com/Kokoabassplayer/explainer-video-kit/releases/download/v0.1.0/tiny-tasks.mp4)

*The demo above ([`docs/demo.mp4`](docs/demo.mp4), 30 s) was made by this repo from
[`scripts/tiny-tasks.yaml`](scripts/tiny-tasks.yaml) and a tiny self-made app
([`examples/tiny-tasks/`](examples/tiny-tasks/)). Its narrator is a designed voice (VoxCPM2 voice design, no real
person). Self-check: PASS, 4/4 steps annotated, 6 pins, 0 over interface text, no dead air, 11/11 lines read back by Whisper.*

## Quick start

You need ffmpeg, Node.js 22+, git and Python 3.10+ ([uv](https://docs.astral.sh/uv/) recommended). For the voice:
a free [Kaggle](https://www.kaggle.com) account with a verified phone (`uv tool install kaggle && kaggle auth login`),
or Colab compute units, or ~8 GB of free memory to run it on your own computer.

1. **Install**

   ```bash
   git clone --recursive https://github.com/Kokoabassplayer/explainer-video-kit
   cd explainer-video-kit && ./setup.sh
   ```

2. **Give it a voice**: put a 10–20 s recording of the narrator at `voice/ref.wav` and its exact words in
   `voice/ref.txt` (your own voice, or one whose owner agreed). No recording? Design one:

   ```bash
   .venv/bin/python tools/design-voice.py "A calm, warm narrator, clear and friendly" \
     --text "In this short video, I will show you how the new feature works, one step at a time."
   ```

3. **Make the demo, then your own**

   ```bash
   ./make-video scripts/tiny-tasks.yaml          # -> out/tiny-tasks.mp4, -poster.png, -blurb.txt, check/
   ```

   For your app: capture its screens like [`examples/tiny-tasks/capture.ts`](examples/tiny-tasks/capture.ts),
   copy the script, and follow [`docs/script-format.md`](docs/script-format.md).
   `--tts fake --no-render` builds the layout in a second, without a voice, for a quick look.

## How it works

```
capture (PNG + target rects + UI text boxes) ─┐
script.yaml ── lines ── clean-voice (Kaggle → Colab → local → Space) ── cleaned wavs (cached)
                └── timeline from the real line lengths ── HyperFrames composition ── render ── mux ── checks
```

- **Motion system.** One set of timing tokens for every video (camera 0.85 s `power2.inOut`, ring draw 0.55 s,
  soft spring pins, annotations leave before the camera moves). Rendering is deterministic: one paused GSAP
  timeline that [HyperFrames](https://github.com/heygen-com/hyperframes) seeks frame by frame.
- **Rail layout** (`layout: rail`): no text over the interface (ring + numbered pin, words in the rail), a step
  progress bar with phase tags, cursor-driven clicks, and an item tray that tallies what the feature makes. The
  older `classic` layout (labels beside the rings) is still there. Details: [`docs/script-format.md`](docs/script-format.md).
- **Theme**: [`theme/default.yaml`](theme/default.yaml) holds the colours, the brand mark and the on-screen words
  (English and Thai). Copy it, change it, set `theme:` in a script.
- **Checks on every build**: 1 frame per second, every step shows an annotation, no gap of 2 s or more inside a step,
  no dead air over 3 s, no label or pin over interface text (geometry from the capture), and Whisper reads every
  narration line back (an unclear line is regenerated).

## The method

The way these videos are made is the method of **Nuttapong Buttprom (ณัฐพงษ์ บุตรพรหม)**
([@Kokoabassplayer](https://github.com/Kokoabassplayer)): a story that goes benefit → before/after → steps →
summary; one fixed narrator voice cloned from a single reference; his clean-voice chain on every line
(DeepFilterNet → two-pass loudnorm to -16 LUFS → trim, from [clean-voice](https://github.com/Kokoabassplayer/clean-voice),
included here as `vendor/clean-voice`); every annotation in free space, never over the interface; and a video
that checks itself before anyone watches it.

## Files

```
make-video                 the one command (runs kit/build.py)
setup.sh                   Python env, clean-voice (pinned), deep-filter (SHA-256 checked)
kit/build.py               timeline, motion system, rail layout, composition, render, mux, poster
kit/voice.py               narrator voice: backend choice + cache, generation and cleaning by clean-voice
kit/check_video.py         1-fps self-check; kit/check_lines.py: Whisper read-back; kit/check_voice.py: speaker check
kit/assets/                fonts (Sarabun, Plus Jakarta Sans) and GSAP, local: no network at render time
theme/default.yaml         neutral theme
capture/shot.ts            capture contract (Bun.WebView)
examples/tiny-tasks/       the demo app, its capture script and its four screenshots
scripts/tiny-tasks.yaml    the demo script
tools/design-voice.py      design a narrator voice from a description (Kaggle)
skills/explainer-video/    the agent skill
docs/script-format.md      every script key, the rail layout parts, the checks
```

Install the skill for Claude Code: `cp -R skills/explainer-video ~/.claude/skills/` (it points back to this
folder). Other agents that read `SKILL.md` skills: copy it into their skills folder.

Licence: MIT. Third-party parts: [`THIRD_PARTY.md`](THIRD_PARTY.md).

---

## ภาษาไทย

เปลี่ยนภาพหน้าจอแอปไม่กี่ภาพ กับสคริปต์ YAML สั้นๆ ให้เป็นวิดีโออธิบายฟีเจอร์ที่มีเสียงบรรยาย มีวงกำกับ และมีการเคลื่อนไหว:
กล้องค่อยๆ เลื่อนไปที่ปุ่ม วงสีวาดรอบปุ่มนั้น หมุดตัวเลขบอกว่าคืออะไรในแถบข้างแอป เคอร์เซอร์คลิกให้ดู แถบความคืบหน้านับขั้นตอน
และเสียงผู้บรรยายเสียงเดียวอ่านทุกประโยค ทุกครั้งที่สร้างวิดีโอ ระบบตรวจตัวเองทีละเฟรม ใช้เป็นสกิลของเอเจนต์ได้ด้วย: บอกเอเจนต์ว่า
*"ทำวิดีโออธิบายฟีเจอร์ X"*

วิดีโอตัวอย่างด้านบน (30 วินาที) สร้างจาก repo นี้เอง เสียงผู้บรรยายเป็นเสียงที่ออกแบบด้วย VoxCPM2 (ไม่ใช่เสียงของคนจริง)
ผลตรวจ: PASS ครบทุกขั้นตอน ไม่มีหมุดทับตัวหนังสือในแอป ไม่มีช่วงเงียบ และ Whisper อ่านกลับได้ครบ 11/11 ประโยค

### เริ่มใช้ใน 3 ขั้น

ต้องมี ffmpeg, Node.js 22 ขึ้นไป, git และ Python 3.10 ขึ้นไป สำหรับเสียง: บัญชี Kaggle ฟรีที่ยืนยันเบอร์โทรแล้ว
(`uv tool install kaggle && kaggle auth login`) หรือ Colab compute units หรือหน่วยความจำว่างราว 8 GB เพื่อรันในเครื่องตัวเอง

1. **ติดตั้ง**

   ```bash
   git clone --recursive https://github.com/Kokoabassplayer/explainer-video-kit
   cd explainer-video-kit && ./setup.sh
   ```

2. **ใส่เสียงผู้บรรยาย**: ไฟล์เสียง 10–20 วินาทีที่ `voice/ref.wav` และคำพูดในไฟล์นั้นแบบตรงตัวทุกคำที่ `voice/ref.txt`
   (เสียงของคุณเอง หรือเสียงที่เจ้าของยินยอม) ถ้ายังไม่มี ให้ออกแบบเสียงขึ้นมา:

   ```bash
   .venv/bin/python tools/design-voice.py "A calm, warm narrator, clear and friendly" \
     --text "ในวิดีโอสั้นๆ นี้ เราจะพาคุณดูฟีเจอร์ใหม่ทีละขั้นตอน"
   ```

3. **สร้างวิดีโอตัวอย่าง แล้วทำของคุณเอง**

   ```bash
   ./make-video scripts/tiny-tasks.yaml          # -> out/tiny-tasks.mp4, -poster.png, -blurb.txt, check/
   ```

   สำหรับแอปของคุณ: เก็บภาพหน้าจอตามแบบ [`examples/tiny-tasks/capture.ts`](examples/tiny-tasks/capture.ts)
   คัดลอกสคริปต์ แล้วดูคีย์ทั้งหมดใน [`docs/script-format.md`](docs/script-format.md)
   ใส่ `lang: th` ในสคริปต์เพื่อใช้คำบนจอภาษาไทยและตรวจเสียงภาษาไทย ฟอนต์ Sarabun รองรับภาษาไทยอยู่แล้ว
   ส่วน `--tts fake --no-render` จะจัดเลย์เอาต์เสร็จในไม่กี่วินาทีโดยยังไม่ทำเสียง ใช้ดูภาพรวมได้เร็ว

### วิธีคิดเบื้องหลัง

วิธีทำวิดีโอแบบนี้เป็นวิธีของ **ณัฐพงษ์ บุตรพรหม (Nuttapong Buttprom)**: เล่าเรื่องจากประโยชน์ → ก่อน/หลัง → ทีละขั้นตอน → สรุป,
ใช้เสียงผู้บรรยายเสียงเดียวที่โคลนจากไฟล์ต้นแบบไฟล์เดียว, ทำความสะอาดเสียงทุกประโยคด้วยวิธี
[clean-voice](https://github.com/Kokoabassplayer/clean-voice) ของเขา (DeepFilterNet → loudnorm สองรอบที่ -16 LUFS → ตัดช่วงเงียบ),
วางคำอธิบายในที่ว่างเสมอ ไม่ทับหน้าจอแอป และให้วิดีโอตรวจตัวเองก่อนที่ใครจะได้ดู

สัญญาอนุญาต MIT ส่วนประกอบจากภายนอกดูที่ [`THIRD_PARTY.md`](THIRD_PARTY.md)
