// Capture that survives being offline: lines are queued on the device with an idem_key and the time they
// were typed, then sent in order whenever the server can be reached. No DOM here, so it can be tested.

/** A random id. crypto.randomUUID needs https; Bounty is often plain http on a LAN, so fall back. */
export function uuid(c = globalThis.crypto) {
  if (c?.randomUUID) return c.randomUUID();
  const b = new Uint8Array(16);
  if (c?.getRandomValues) c.getRandomValues(b);
  else for (let i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const x = [...b].map((v) => v.toString(16).padStart(2, "0")).join("");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

export function createQueue(storage, name = "bountyCaptureQueue") {
  const read = () => {
    try { const v = JSON.parse(storage.getItem(name) || "[]"); return Array.isArray(v) ? v : []; } catch { return []; }
  };
  const write = (items) => { try { storage.setItem(name, JSON.stringify(items)); } catch { /* storage full or off */ } };
  return {
    all: read,
    size: () => read().length,
    /** Queue a line. `at` is when it was typed: "tomorrow" means the day after that. */
    push(text, now = new Date()) {
      const item = { key: uuid(), text: String(text), at: now.toISOString() };
      write([...read(), item]);
      return item;
    },
    remove(key) { write(read().filter((i) => i.key !== key)); },
  };
}

/**
 * Send everything queued, oldest first, stopping at the first thing that can't go through right now.
 * `send(item)` resolves to { status, data } and rejects when the server can't be reached.
 *   2xx           sent: removed from the queue (a retry of the same key is safe: the server counts it once)
 *   401           stop and ask for a login; nothing is lost
 *   5xx / offline stop and try again later
 *   other 4xx     the server refused this line for good: drop it and report it
 */
let busy = false;
export async function flush(queue, send) {
  const out = { sent: [], dropped: [], stalled: false, needsLogin: false };
  if (busy) return { ...out, stalled: true };
  busy = true;
  try {
    for (const item of queue.all()) {
      let r;
      try { r = await send(item); } catch { out.stalled = true; break; }
      if (r.status >= 200 && r.status < 300) { queue.remove(item.key); out.sent.push({ item, data: r.data }); }
      else if (r.status === 401) { out.needsLogin = true; out.stalled = true; break; }
      else if (r.status >= 500 || r.status === 429 || r.status === 408) { out.stalled = true; break; }
      else { queue.remove(item.key); out.dropped.push({ item, error: r.data?.detail || `Error ${r.status}` }); }
    }
  } finally {
    busy = false;
  }
  return out;
}
