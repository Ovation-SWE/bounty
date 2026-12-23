// Optional Claude features. Off until the owner adds a key in Settings › AI; while it's off, no AI button,
// microphone or palette item appears anywhere. Every call is previewed first ("This is what will be sent to
// Anthropic") unless this device chose to skip the preview.

import { get, post } from "./api.js";
import { h, showModal, toast } from "./ui.js";

let status = null;
export const aiStatus = () => status;
/** True when AI is set up and this person may use it. */
export const aiOn = () => Boolean(status?.enabled && status?.canUse);
export const setAiStatus = (s) => { status = s; };
export async function loadAi() {
  try { status = await get("/api/ai"); } catch { /* offline: keep what we had */ }
  return status;
}

const SKIP = "bountyAiSkipPreview";
export function skipPreview() {
  try { return localStorage.getItem(SKIP) === "1"; } catch { return false; }
}
export function setSkipPreview(on) {
  try { if (on) localStorage.setItem(SKIP, "1"); else localStorage.removeItem(SKIP); } catch { /* private mode */ }
}

/** Call an AI endpoint. Shows the exact request first (unless skipped on this device). Resolves to null if the
 *  person cancels. */
export async function aiCall(path, body = {}) {
  if (!skipPreview()) {
    const pv = await post(path, { ...body, preview: true });
    if (!(await confirmPreview(pv))) return null;
  }
  toast("Asking Claude…");
  return post(path, body);
}

function confirmPreview(pv) {
  return new Promise((resolve) => {
    const req = pv.request;
    const skip = h("input", { type: "checkbox", name: "skip" });
    const dlg = h("dialog", { class: "ask ai-preview", "aria-labelledby": "aiPvTitle" },
      h("form", { method: "dialog" },
        h("h3", { id: "aiPvTitle" }, "This is what will be sent to Anthropic"),
        h("p", { class: "muted small" }, pv.sends),
        h("p", { class: "small" }, `${req.method} ${req.url}`),
        req.body ? h("pre", { class: "ai-body", tabindex: "0" }, JSON.stringify(req.body, null, 2)) : null,
        h("p", { class: "muted small" }, "Your API key is added when it's sent; it isn't shown here."),
        h("label", { class: "row small" }, skip, h("span", {}, "Don't show this again on this device")),
        h("div", { class: "row end" },
          h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Cancel"),
          h("button", { value: "ok", class: "primary" }, "Send"))));
    dlg.addEventListener("close", () => {
      const yes = dlg.returnValue === "ok";
      if (yes && skip.checked) setSkipPreview(true);
      dlg.remove();
      resolve(yes);
    });
    showModal(dlg);
    dlg.querySelector("button[value=ok]").focus();
  });
}

/** In the Android app: the system's speech sheet, behind the bit of SpeechRecognition quick add uses. One result,
 *  no interim ones; the sheet ends by itself. */
class AndroidSpeech {
  constructor() { this.lang = ""; this.interimResults = false; this.continuous = false; this.onresult = this.onerror = this.onend = null; }
  start() {
    window.__bountyHeard = (text) => {
      window.__bountyHeard = null;
      if (text) this.onresult?.({ results: [[{ transcript: text }]] });
      else this.onerror?.({ error: "no-speech" });
      this.onend?.();
    };
    window.BountyAndroid.listen(this.lang || "");
  }
  stop() { /* the sheet closes itself */ }
}
const android = typeof window !== "undefined" && window.BountyAndroid?.canListen?.() ? AndroidSpeech : null;

/** The browser's speech recognition (the Mac app's, the Android app's), or null where there is none (then no
 *  microphone is shown). */
export const Speech = typeof window !== "undefined"
  ? (android || window.SpeechRecognition || (window.BountyAndroid ? null : window.webkitSpeechRecognition) || null) : null;
