# Worked example: Narrate (audiobook player)

Narrate is a FastAPI server (Mac or NAS) with a web reader. The reader runs in a browser, in a Mac WKWebView and in an Android WebView, and that Android WebView also works offline through a fetch shim (`phone.js`). All audio plays in `static/app.js`, and the native shells only forward play and pause commands to it. Listening costs 1 point per 3 minutes by default.

## Boundaries found

| Kind | Where |
|---|---|
| Start | `playFrom(p, offset)`: every start path ends here, including `oltCommand("play"/"toggle"/"open"/…)` from the Mac menu bar, Android media controls and the CLI |
| Resume | the fast branch of `togglePlay()`, which resumes the loaded buffer without calling `playFrom` |
| Tick | `listenTick()`, every 5 s, which measures `actx.currentTime` (the audio clock) only while sound is playing |
| Stop | `pause()`, which also saves the position and flushes listening stats, plus `pagehide` |
| Costly server endpoint | `POST /api/tts` with a `book_id` (voice previews have none) |

## Shape: server-side proxy

- `bounty.py` holds a small httpx client (`hello`, `pair`, `claim`, `wallet`, `spend`), a wallet `Cache`, and `may_play()` for the server-side gate.
- The token is kept in `keys.json` under `"bounty"` (env `NARRATE_BOUNTY_TOKEN`). It is not called `BOUNTY_TOKEN`, because that name would clash with the `bounty` CLI's user token.
- Settings: `bountyUrl` and `bountyMinutesPerPoint`, both added to `SERVER_SETTINGS`.
- Endpoints:
  - `GET/PUT/DELETE /api/bounty`: status, config, unpair.
  - `POST /api/bounty/pair` and `/pair/{id}/claim`.
  - The proxy pair `GET /api/bounty/wallet` and `POST /api/bounty/spend`.
  - When Bounty is unreachable they return 503 (the SDK treats it as offline). When Narrate isn't paired or was revoked they return **409, not 401**, because Narrate's pages and phone app read a 401 as "sign in".
- `/api/tts` answers 402 with "Out of Bounty points…" when `may_play()` is false.

## Client

```js
const bounty = { status: null, sdk: null, meter: null };
// boot and refresh: GET /api/bounty; if paired:
bounty.sdk = new BountySDK.Bounty({ url: location.origin, prefix: "/api/bounty", auth: false,
  storage: localStorage, storageKey: "narrateBounty", device: listenDevice });
bounty.meter = new BountySDK.Meter(bounty.sdk, { minutesPerPoint: st.minutesPerPoint, item: "listening",
  onExhausted: bountyOut });   // pause() + toast with an "Open Bounty" action

const bountyOk = () => !bounty.meter || bounty.meter.allowed();       // synchronous gate
async function playFrom(p, offset) {
  if (!bountyOk() && !(await bountyAllows())) return bountyRefused(); // refresh once, then refuse
  ...
}
// togglePlay's fast-resume branch gets `&& bountyOk()`, so a refused resume falls through to playFrom
// listenTick: if (bounty.meter && dt > 0) bounty.meter.tick(dt);
// pause(): bounty.meter?.flush();   pagehide: bounty.meter?.flush();
```

- `auth: false` matters here. Narrate's phone gate reads an `Authorization: Bearer` header before the cookie, so a placeholder token would lock remote phones out.
- `playFrom` stays synchronous when playback is allowed. Callers rely on `playing` being set right away.

## Offline (phone.js)

- Online responses from `/api/bounty`, `/api/bounty/wallet` and `/api/bounty/spend` are mirrored into `bounty.json`.
- Offline, the shim answers them itself:
  - the wallet is the last balance minus queued spends
  - a spend is appended to the queue, de-duplicated by `idem_key`
  - pairing calls fail with "Pair with Bounty while the phone is connected"
- `sync()` sends the queue on reconnect.

## Also

- Settings › Bounty section: URL, minutes per point, Pair/Unpair, and the status with the balance in minutes.
- CLI: `narrate bounty [status] | server URL | price MINUTES | pair | unpair`. Pairing waits with `check_deadline()`.
- README: a "Bounty" section, plus lines in Command line.
- Tests: a `FakeBounty` httpx MockTransport set through `server.BOUNTY_TRANSPORT`. They cover unconfigured means free, the token stays server-side, proxy spends are idempotent, the 402 gate, the stale-cache refresh, 503 when down, 409 when revoked, and that a new URL forgets the pairing.

## Adopting the allowance and bundles (not built in Narrate yet)

How Narrate would move to allowance first, without breaking members who keep the allowance off:

- **Gate.** `listenGate()` calls `bounty.gate()` instead of `canSpend()`. `allow` false pauses playback with the allowance's `message`. When `paid` is false the meter doesn't charge points; when it's true, the meter charges the usual rate times `priceFactor`.
- **Usage.** The audio clock that already feeds `meter.tick(seconds)` also calls `bounty.reportUsage(seconds, "listening")`, batched to about once a minute. The proxy gains `GET /api/bounty/allowance` and `POST /api/bounty/usage`, forwarded unchanged; the phone's fetch shim answers them from its cache and queue while offline, like the wallet and spend calls.
- **Bundles.** A member bundles Narrate's `podcasts` (or `''` for any listening) with a task in Bounty. While a work session on that task runs, `allowance().bundles` lists `{item, session, until}`; Narrate lets that item play even when `gate.allow` is false, reports its usage with `session` (so it doesn't count), and goes back to the normal gate after `until` or when the list no longer has it.

