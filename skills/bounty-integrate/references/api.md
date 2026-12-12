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
| `GET /api/v1/allowance` | Returns `{enabled, day, budgetMin, usedMin, remainingMin, band, message, validUntil, gate:{allow, reason, paid}, priceFactor?, bundles}`. Check `gate.allow` first. |
| `POST /api/v1/usage {usage:[{seconds, item, idem_key, at?, session?}]}` (or one report) | Returns `{...allowance, recorded}`. Always accepted; a repeated `idem_key` is ignored. |

Errors are `{detail: "sentence for the user"}`. A 401 means the app isn't paired, or the user revoked it.

Points have 2 decimal places. The balance can be negative (debt from penalties, rejected tasks or offline use). Without the allowance, a negative balance locks every app until the user earns their way back above zero.

## Allowance first

A member can turn on a daily **allowance**: minutes a day, one pool shared by all their apps, set by how tight their deadlines are (it shrinks as deadlines close in, never below a floor, and only rises within a day). With it on, the order is:

1. **Gate on `gate.allow`** (from `GET /api/v1/allowance`, or the SDK's `gate()`). `reason` is `allowance`, `points`, `noPoints`, `allowanceUsed` or `debt`.
2. **Report usage**: every minute or so of real use, on stop and on exit, `POST /api/v1/usage` (SDK `reportUsage(seconds, item)`). It is always accepted.
3. **Points are an optional price layer.** When `gate.paid` is true the minutes are used up and points buy more: charge your own price times `priceFactor` (it rises with pressure) with the usual spend. When `paid` is false, don't charge points.
4. **Cache until `validUntil`** (the member's next midnight). Offline, subtract your unsent usage from `remainingMin`; past `validUntil`, assume no minutes until Bounty answers.
5. **`message`** is generic and safe to show ("Tightening: 2 tasks due soon."). Bounty never tells an app what the member is working on.

With the allowance off, `enabled` is false and `gate` is the wallet rule (`allow` = balance > 0, `paid` = true), so an allowance-first app works either way. The wallet's `canSpend` follows the gate too, so apps that only read the wallet still obey it.

**Temptation bundles.** `bundles: [{item, session, until}]` lists free windows open now: the member tied an app item to a task, and while they work on that task the item is free. Allow that item even when `gate.allow` is false, and report its usage with `session` so it doesn't count. The window ends when the session does (or at `until`). An app that ignores `bundles` still works.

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

  .allowance()            flush queued usage, then fetch the allowance; offline: cached {offline:true}, or null
  .cachedAllowance()      last allowance minus queued usage, no network   (Python: cached_allowance)
  .gate()                 allowance first: {allow, reason, paid}; never fetched: the wallet rule
  .reportUsage(seconds, item, {key, at, session})   queue, then try to send; never loses a report
                                                    (Python: report_usage)
  .flushUsage()           send queued usage in batches of 500   (Python: flush_usage)

Allowance: the server's fields, plus queuedMin (unsent usage without a session), offline, expired (past
validUntil: remainingMin 0). With queued usage, offline or expired, gate is worked out locally: allowance off ->
wallet rule; server said debt and no points -> debt; remainingMin > 0 -> allowance; priceFactor present and points
available -> points (paid); else allowanceUsed.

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
GET  <prefix>/allowance -> forwards GET /api/v1/allowance
POST <prefix>/usage   -> forwards POST /api/v1/usage unchanged
```
- When Bounty can't be reached, answer **503**. Both SDKs treat 502–504 as offline and keep the spends queued.
- When the app isn't paired, answer **401**.
- Clients use `new Bounty({url: appOrigin, prefix: "/api/<app>/bounty", auth: false})`. With `auth: false` the SDK sends no Authorization header, so the app's own cookie or session auth keeps working.
- Keep the last wallet on the server for the server-side gate (HTTP 402 on the costly endpoint).
