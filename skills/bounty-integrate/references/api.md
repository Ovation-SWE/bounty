# Bounty app API and SDK

The full contract is in `sdk/openapi.yaml` in the Bounty repository.

## HTTP (`/api/v1`, `Authorization: Bearer bty_app_…`)

| Call | Purpose |
|---|---|
| `GET /api/v1/hello` | `{app:"bounty", api:1}` (no auth). Use it to check a URL. |
| `POST /api/v1/pair {name}` | Returns `{pairId, code, expiresIn}` (no auth). Show `code` to the user. |
| `POST /api/v1/pair/{pairId}/claim` | Returns `{status:"pending"}` until the user approves, then `{status:"approved", token, appId, name}`, once. 403 means declined, 410 means expired or already used. |
| `GET /api/v1/wallet` | Returns `{balance, canSpend, pending, asOf}`. `canSpend` = balance > 0. |
| `POST /api/v1/spend {spends:[{points, item, idem_key, at?, device?}]}` | Returns `{...wallet, recorded}`. Always accepted, even past zero. A repeated `idem_key` is ignored. |
| `GET /api/v1/me` | Returns `{id, name}` for this app. |

Errors are `{detail: "sentence for the user"}`. A 401 means the app isn't paired, or the user revoked it.

Points have 2 decimal places. The balance can be negative (debt from penalties, rejected tasks or offline use). A negative balance locks every app until the user earns their way back above zero.

## SDK semantics (identical in JS and Python)

```
Bounty(url, token, storage/store, device, prefix="/api/v1", auth=true)
  .paired                 token set?
  .wallet()               flush the queue, then fetch the wallet; offline: cached wallet {offline:true}, or null
  .cached()               last wallet minus queued spends, no network
  .canSpend()             hard gate: wallet && wallet.canSpend (offline: cached; no cache: false)
  .spend(points, item)    queue (with a fresh idem_key), then try to send; never loses a spend
  .flush()                send the queue in batches of 500
  .pair(appName)          Pairing {code, poll(), wait()}; sets .token when approved

Wallet: balance, queued, available = balance - queued, canSpend = available > 0, pending, asOf, offline

Meter(bounty, minutesPerPoint | pointsPerMinute, item, flushEvery=60s, onExhausted, clock)
  .start()        gate + begin wall-time metering; false (and onExhausted) if nothing to spend
  .update()       wall-time mode: account time since the last update
  .tick(seconds)  own-clock mode: account real usage
  .stop()         update, stop, flush
  .flush()        spend what's owed, in whole hundredths
  .allowed()      cached available minus owed > 0
  onExhausted fires once when allowed() turns false; metering stops
```

JS: `import { Bounty, Meter } from "./bounty.js"`, or `window.BountySDK` from `bounty.global.js`. Every network method returns a Promise. `storage` is anything localStorage-shaped.
Python: `from bounty_sdk import Bounty, Meter, FileStore`. The calls are synchronous (httpx). Use `FileStore(path)` to keep the queue between runs.

## Proxy shape (token on the app's server)

Use this when the app has its own server. The server exposes:
```
GET  <prefix>/wallet  -> forwards GET /api/v1/wallet with the stored token
POST <prefix>/spend   -> forwards POST /api/v1/spend unchanged (client idem_keys pass through)
```
- When Bounty can't be reached, answer **503**. Both SDKs treat 502–504 as offline and keep the spends queued.
- When the app isn't paired, answer **401**.
- Clients use `new Bounty({url: appOrigin, prefix: "/api/<app>/bounty", auth: false})`. With `auth: false` the SDK sends no Authorization header, so the app's own cookie or session auth keeps working.
- Keep the last wallet on the server for the server-side gate (HTTP 402 on the costly endpoint).
