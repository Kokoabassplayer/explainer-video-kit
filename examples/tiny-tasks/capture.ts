/**
 * Capture the Tiny Tasks demo: four clean screenshots + the rectangles the script annotates.
 *
 *   bun examples/tiny-tasks/capture.ts        # -> examples/tiny-tasks/capture/{NN-<shot>.png, shots.json}
 *
 * The same pattern works for any web app: open each state, then rec.shot(view, id, { name: "<JS expression -> Element>" }).
 */
import { join } from "node:path"
import { pathToFileURL } from "node:url"
import { Recorder, Smallest, Union } from "../../capture/shot.ts"

const here = import.meta.dir
const size = { width: 1280, height: 800, dpr: 2 }
const view = new Bun.WebView({ backend: { type: "chrome", url: false }, width: size.width, height: size.height })
await view.navigate("about:blank")
await view.cdp("Emulation.setDeviceMetricsOverride", { width: size.width, height: size.height, deviceScaleFactor: size.dpr, mobile: false })
const open = async (state: string) => {
  const url = pathToFileURL(join(here, "index.html"))
  url.searchParams.set("state", state)
  await view.navigate(url.toString())
}
const rec = Recorder(join(here, "capture"), size)

await open("list")
await rec.shot(view, "list", { new: `document.getElementById("new")`, list: `document.getElementById("list")` })

await open("dialog")
await rec.shot(view, "dialog", {
  title: `document.getElementById("title")`,
  days: Union(`document.querySelector(".day")`, `document.querySelector(".day:last-child")`),
  dialog: `document.getElementById("dlg")`,
})

await open("filled")
await rec.shot(view, "filled", {
  title: `document.getElementById("title")`,
  friday: `document.getElementById("fri")`,
  save: `document.getElementById("save")`,
  dialog: `document.getElementById("dlg")`,
})

await open("saved")
await rec.shot(view, "saved", {
  fresh: `document.querySelector("li.fresh")`,
  due: Smallest(["Fri"], "li.fresh"),
  count: `document.getElementById("count")`,
  toast: `document.getElementById("toast")`,
  list: `document.getElementById("list")`,
})

const missing = await rec.save()
view.close()
process.exit(missing.length ? 1 : 0)
