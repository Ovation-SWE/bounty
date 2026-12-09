// Settings › AI: the optional Claude API key. Write-only: the key is never shown again once saved.

import { patch } from "../lib/api.js";
import { Speech, aiCall, loadAi, setAiStatus, setSkipPreview, skipPreview } from "../lib/ai.js";
import { ask, fill, h, run, toast } from "../lib/ui.js";

export async function aiPage(el) {
  const s = await loadAi();
  if (!s) { fill(el, h("p", { class: "empty" }, "Can't reach Bounty right now.")); return; }
  const about = h("div", { class: "card" }, h("h3", {}, "What is sent, and when"),
    h("p", {}, s.sends),
    h("ul", { class: "small" },
      h("li", {}, "Assist: what you type or say becomes proposed tasks. Nothing is added until you pick them."),
      h("li", {}, "Ask AI (in search, ⌘K): describe a list in plain English and see the matching tasks."),
      h("li", {}, Speech ? "Voice: your browser turns speech into text before anything reaches Bounty. Some browsers (Chrome) use their maker's servers for this."
        : "Voice isn't available in this browser.")),
    h("p", { class: "muted small" }, "Before each call you see exactly what will be sent. Anthropic runs the model; Bounty never sends anything on its own. To turn AI off, remove the key."));

  if (!s.canConfigure) {
    fill(el, h("div", { class: "card" }, h("h3", {}, "AI"),
      h("p", { class: "muted" }, s.enabled ? "On. The owner set it up." : "Off. Only the owner can turn it on.")), about);
    return;
  }

  const key = h("input", { name: "key", type: "password", autocomplete: "off", spellcheck: "false",
    placeholder: s.keySet ? "A key is saved. Type a new one to replace it." : "sk-ant-…" });
  const model = h("select", { name: "model" }, ...s.models.map((m) => h("option", { value: m.id, selected: m.id === s.model }, m.label)));
  if (!s.models.some((m) => m.id === s.model)) model.prepend(h("option", { value: s.model, selected: true }, s.model));
  const form = h("form", { class: "card fields" },
    h("h3", { class: "wide" }, "Claude API key"),
    h("p", { class: "muted wide" }, s.enabled ? `AI is on, using ${s.model}.` : "AI is off. Add a key from the Anthropic Console (console.anthropic.com) to turn it on."),
    h("label", { class: "field wide" }, h("span", {}, "API key (write-only)"), key),
    h("label", { class: "field wide" }, h("span", {}, "Model"), model),
    h("div", { class: "row wrap wide" }, h("button", { class: "primary" }, "Save"),
      s.keySet ? h("button", { type: "button", class: "ghost", onclick: run(async () => {
        const r = await aiCall("/api/ai/test");
        if (r) toast(`The key works with ${r.name}.`);
      }) }, "Test key") : null,
      s.keySet ? h("button", { type: "button", class: "danger", onclick: run(async () => {
        if (!(await ask({ title: "Remove the key and turn AI off?", ok: "Remove", danger: true }))) return;
        setAiStatus(await patch("/api/ai", { key: null }));
        toast("AI is off");
        await aiPage(el);
      }) }, "Remove key") : null));
  form.addEventListener("submit", run(async () => {
    const body = { model: model.value };
    if (key.value.trim()) body.key = key.value.trim();
    setAiStatus(await patch("/api/ai", body));
    toast("Saved");
    await aiPage(el);
  }));

  const box = h("input", { type: "checkbox", checked: !skipPreview() });
  box.addEventListener("change", () => setSkipPreview(!box.checked));
  const device = h("div", { class: "card" }, h("h3", {}, "This device"),
    h("label", { class: "row" }, box, h("span", {}, "Show what will be sent before each AI call")));

  fill(el, form, device, about);
}
