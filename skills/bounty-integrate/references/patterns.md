# Finding usage boundaries and wiring the gate

## Search heuristics

Run these with your search tool, then read every hit. Hits are leads, not answers.

| Kind of app | Search for | Boundaries |
|---|---|---|
| Media / audio / video | `play(`, `pause(`, `resume`, `togglePlay`, `onended`, `AudioContext`, `MediaSession`, `setActionHandler`, `ExoPlayer`, `MediaSession.Callback`, `AVPlayer` | Start: every play/resume entry, including media keys, notifications and remote commands. Tick: the timeupdate or audio-clock loop. Stop: pause, end, error, page hide. |
| Games | `requestAnimationFrame`, `gameLoop`, `startGame`, `resume`, `onPause` | Start: start/resume. Tick: the frame loop (use real elapsed time). Stop: pause, blur, exit. |
| Reading / browsing / screen time | `visibilitychange`, `focus`, `blur`, `IntersectionObserver`, `onResume`, `onPause` | Meter only while visible and active. Stop on hidden. |
| Per-use features | the action's handler: `export`, `generate`, `download`, `unlock`, CLI subcommands | Check `canSpend()`, run the action, then `spend(price, item)` only on success. |
| Background jobs | queue/worker entry points | Charge when the job is enqueued, refund nothing (keep it simple), and gate the enqueue. |

Also search for **every caller** of the start functions: command routers (`switch (cmd)`), deep links, native bridges (`evaluateJavascript`, `postMessage`, `WKScriptMessageHandler`), keyboard handlers, autoplay on load and "continue where you left off".

## Shapes

### A. Web client talking to its own server (recommended when there's a server)

Server:
- Store the Bounty URL in settings and the token in the app's secret store.
- Add endpoints: `GET/PUT <app>/bounty` (status/config), `POST <app>/bounty/pair`, `POST <app>/bounty/pair/{id}/claim`, `DELETE <app>/bounty` (unpair), and the proxy pair `GET <prefix>/wallet` / `POST <prefix>/spend`.
- Return 402 from the costly endpoint while the cached wallet can't spend.

Client:
```js
const { Bounty, Meter } = window.BountySDK;
const bounty = new Bounty({ url: location.origin, prefix: "/api/bounty", auth: false, storage: localStorage, device });
const meter = new Meter(bounty, { minutesPerPoint: 3, item: "listening", onExhausted: () => { pause(); toast("Out of Bounty points"); } });
// before starting:   if (bountyOn && !(await bounty.canSpend())) { toast(...); return; }
// in the real-use tick:   if (bountyOn && playing) meter.tick(secondsOfRealUse);
// on pause / pagehide:    meter.flush();
```

### B. Standalone client (no server of its own)

Pair the client itself (`bounty.pair(name)`), keep the token in the platform's secret store (Keychain, Android Keystore-backed prefs, the OS credential store, or a 0600 file), and call Bounty directly. The Bounty server allows any origin with header auth.

### C. Python server or CLI app

```python
from bounty_sdk import Bounty, Meter, FileStore
bounty = Bounty(settings.bounty_url, keys.get("bounty"), store=FileStore(data / "bounty.json"), device=host)
if bounty.paired and not bounty.can_spend():
    raise UserError("Out of Bounty points: finish a task in Bounty to earn more.")
```
For per-use: `bounty.spend(price, "export: <name>")` after the action succeeds.

### D. Native Android / iOS

Port the client (about 150 lines): the wallet cache plus a queue in SharedPreferences or UserDefaults, `idem_key` = a UUID per spend, and a flush every 60 s, on pause and on connectivity regained. Gate in the player's `play()`/`onPlay`, and meter from the player's position delta, not wall time.

## Out-of-points UX

- Say it in plain words, with the way out: "Out of Bounty points: finish a task to earn more."
- Offer "Open Bounty" when the app can open a URL.
- Don't lose the user's state: pause through the app's normal path, so its position and progress are saved.
- Show the balance in the app's settings or status area when that's cheap to do.
