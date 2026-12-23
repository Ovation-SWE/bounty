// New versions of the web app. The service worker answers from its cache (so the app opens at once), which means a
// new version waits until a page asks for it. Just after opening, before anything was touched, the page takes it by
// itself; later it says so, and you reload when it suits you.

import { toast } from "./ui.js";

const HOUR = 3600000, EARLY = 6000;

export async function watchForUpdates() {
  const sw = navigator.serviceWorker;
  if (!sw) return;
  const had = Boolean(sw.controller); // without one, this is the first visit: nothing old to replace
  let touched = false, asked = false, checked = Date.now();
  for (const type of ["pointerdown", "keydown", "input"]) window.addEventListener(type, () => { touched = true; }, { capture: true, once: true });

  sw.addEventListener("controllerchange", () => {
    if (asked) location.reload();
    else if (had) toast("Bounty was updated", { label: "Reload", run: () => location.reload() }); // another tab took it
  });

  const reg = await sw.register("/sw.js");
  const take = (worker) => { asked = true; worker.postMessage("skipWaiting"); };
  const waiting = () => {
    const w = reg.waiting;
    if (!w || !sw.controller) return;
    if (!touched && performance.now() < EARLY) take(w);
    else toast("A new version of Bounty is ready", { label: "Reload", run: () => (reg.waiting ? take(reg.waiting) : location.reload()) });
  };
  waiting();
  reg.addEventListener("updatefound", () => {
    const w = reg.installing;
    w?.addEventListener("statechange", () => { if (w.state === "installed") waiting(); });
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || Date.now() - checked < HOUR) return;
    checked = Date.now();
    reg.update().catch(() => {});
  });
}
