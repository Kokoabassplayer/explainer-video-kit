/**
 * Capture contract: clean screenshots (no rings, no captions) + the exact rectangles of the controls a video will
 * annotate + the box of every visible piece of interface text. Your Bun.WebView script drives the app (a demo or
 * test build with synthetic data) and calls `rec.shot(view, id, targets)` at each state; the kit turns shots.json
 * into the annotated, narrated video. Example: examples/tiny-tasks/capture.ts.
 *
 *   import { Recorder } from "../../capture/shot.ts"
 *   const rec = Recorder("captures/my-feature", { width: 1280, height: 800, dpr: 2 })
 *   await rec.shot(view, "picker", { field: `document.getElementById("artist")` })
 *   await rec.save()
 *
 * A target is a JS expression evaluated in the page that returns an Element (or null). Rects are CSS px of the
 * viewport. Open the view at width × height with deviceScaleFactor = dpr, light theme.
 */
import { mkdirSync, rmSync } from "node:fs"
import { join } from "node:path"

export type Rect = readonly [number, number, number, number]

/** Target helper: the smallest visible element (inside `scope`) whose text contains every one of `texts`. */
export const Smallest = (texts: ReadonlyArray<string | RegExp>, scope = "body") => `(() => {
  const want = [${texts.map((t) => (t instanceof RegExp ? t.toString() : JSON.stringify(t))).join(",")}]
  const has = (n) => { const s = (n.innerText || n.value || n.getAttribute("aria-label") || "").replace(/\\s+/g, " "); return want.every((w) => typeof w === "string" ? s.includes(w) : w.test(s)) }
  const root = document.querySelector(${JSON.stringify(scope)}) || document.body
  const hits = [...root.querySelectorAll("*")].filter((n) => { const b = n.getBoundingClientRect(); return b.width > 0 && b.height > 0 && b.bottom > 0 && b.top < innerHeight && has(n) })
  hits.sort((a, b) => { const x = a.getBoundingClientRect(), y = b.getBoundingClientRect(); return x.width * x.height - y.width * y.height })
  return hits[0] || null
})()`

/** Target helper: the union box of several targets, as a fake element with getBoundingClientRect. */
export const Union = (...exprs: ReadonlyArray<string>) => `(() => {
  const boxes = [${exprs.join(",")}].filter(Boolean).map((n) => n.getBoundingClientRect())
  if (!boxes.length) return null
  const l = Math.min(...boxes.map((b) => b.left)), t = Math.min(...boxes.map((b) => b.top))
  const r = Math.max(...boxes.map((b) => b.right)), btm = Math.max(...boxes.map((b) => b.bottom))
  return { getBoundingClientRect: () => ({ left: l, top: t, width: r - l, height: btm - t, right: r, bottom: btm }) }
})()`
type Shot = { readonly id: string; readonly file: string; readonly rects: Record<string, Rect>; readonly text: ReadonlyArray<Rect> }

export const Recorder = (dir: string, viewport: { readonly width: number; readonly height: number; readonly dpr: number }) => {
  rmSync(dir, { recursive: true, force: true })
  mkdirSync(dir, { recursive: true })
  const shots: Array<Shot> = []
  const missing: Array<string> = []
  return {
    shot: async (view: Bun.WebView, id: string, targets: Record<string, string> = {}, settle = 300) => {
      await Bun.sleep(settle)
      // The first target must be on screen: scroll it to the centre if it is not.
      const first = Object.values(targets)[0]
      if (first) {
        const moved = await view.evaluate<boolean>(`(() => { try { const n = ${first}; if (!n || !n.scrollIntoView) return false; const b = n.getBoundingClientRect(); if (b.top >= 60 && b.bottom <= innerHeight - 20) return false; n.scrollIntoView({ block: "center" }); return true } catch (e) { return false } })()`)
        if (moved) await Bun.sleep(400)
      }
      // Hide the caret and any focus ring flicker so stills match between runs.
      await view.evaluate(`(() => { let s = document.getElementById("kit-still"); if (!s) { s = document.createElement("style"); s.id = "kit-still"; s.textContent = "*{caret-color:transparent!important}"; document.head.append(s) } })()`)
      const rects = await view.evaluate<Record<string, Rect>>(`(() => {
        const out = {}
        const targets = ${JSON.stringify(targets)}
        for (const [name, expr] of Object.entries(targets)) {
          try {
            const n = eval(expr)
            if (!n) continue
            const b = n.getBoundingClientRect()
            if (b.width === 0 && b.height === 0) continue
            out[name] = [b.left, b.top, b.width, b.height].map((v) => Math.round(v * 10) / 10)
          } catch (e) {}
        }
        return out
      })()`)
      // Every visible piece of UI text (inside an open dialog only, when one is open): labels must keep clear of it.
      const text = await view.evaluate<Array<Rect>>(`(() => {
        const root = document.querySelector("dialog[open]") || document.body
        const out = []
        const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
        const range = document.createRange()
        let n
        while ((n = walk.nextNode()) && out.length < 3000) {
          if (!n.textContent.trim() || !n.parentElement) continue
          const cs = getComputedStyle(n.parentElement)
          if (cs.visibility === "hidden" || cs.display === "none" || cs.opacity === "0") continue
          range.selectNodeContents(n)
          for (const b of range.getClientRects()) {
            if (b.width < 2 || b.height < 2 || b.bottom < 0 || b.top > innerHeight || b.right < 0 || b.left > innerWidth) continue
            out.push([b.left, b.top, b.width, b.height].map((v) => Math.round(v)))
          }
        }
        for (const el of root.querySelectorAll("input, textarea, select")) {
          const v = el.value || el.placeholder || ""
          const b = el.getBoundingClientRect()
          if (!v || b.width < 2 || b.bottom < 0 || b.top > innerHeight) continue
          out.push([b.left + 8, b.top + 6, Math.min(b.width - 16, v.length * 8 + 12), b.height - 12].map((x) => Math.round(x)))
        }
        return out
      })()`)
      for (const name of Object.keys(targets)) if (!rects[name]) missing.push(`${id}.${name}`)
      const file = `${String(shots.length).padStart(2, "0")}-${id}.png`
      await Bun.write(join(dir, file), await view.screenshot())
      shots.push({ id, file, rects, text })
      console.log(`shot ${file}`, JSON.stringify(rects), `text boxes: ${text.length}`)
    },
    save: async () => {
      await Bun.write(join(dir, "shots.json"), JSON.stringify({ viewport, shots, missing }, null, 2))
      if (missing.length) console.warn("targets not found:", missing.join(", "))
      return missing
    }
  }
}
