---
name: bounty-integrate
description: Add Bounty to an app, so that using the app (or parts of it) costs points the user earns by finishing tasks in Bounty, with a hard stop when the points run out. Use when the user asks to integrate, connect, gate or meter an app with Bounty, make an app "cost points", or pair an app with their Bounty.
---

# Integrate Bounty into an app

Bounty is a self-hosted todo app. Finishing a task earns points, and paired apps spend those points. **The app owns its prices.** It decides what costs points and how much (for example "listening: 1 point per 3 minutes"). Bounty is only a wallet: it records `{points, item}` and reports the balance.

Bounty also has an optional **allowance**: minutes a day, shared by all the user's apps, that shrink as their deadlines close in. Integrate **allowance first**: gate on `gate.allow` from the allowance, report usage, and keep points as a price layer for time past the allowance (`gate.paid`). With the allowance off, the same gate falls back to the balance, so one integration covers both.

You are adding to an app in the current repository:
- a **gate** that refuses usage when `gate.allow` is false (allowance used up, or the balance is 0 or below)
- **usage reports** of real use (`reportUsage`)
- a **meter** or **charge** that spends points as the app is used
- **pairing**, a **settings** entry and **token storage**
- **offline** behaviour

Read `references/api.md` for the HTTP contract and the SDK API before writing code. `references/narrate-example.md` shows a complete integration: a web player with its own server and an offline phone.

## 1. Learn the app

- Read its CLAUDE.md, AGENTS.md, README and contributing notes, and follow them over this skill: test commands, CLI parity, API rules, commit style.
- Identify the stack and every place usage runs: web, server, desktop shell, mobile, CLI.
- Find the **usage boundaries**, the code paths that start, continue and stop the thing that costs points. Search with `references/patterns.md`, then read each hit.
  - **Time-based** (playback, sessions, screen time): every start and resume path, every stop and pause path, and the tick loop or clock that measures real use.
  - **Per-use** (an export, a generation, an unlock): the single entry point that performs the action.
- Find the app's existing building blocks, and reuse them rather than adding new ones:
  - how it shows errors or toasts
  - where settings and secrets are stored
  - how it makes outbound HTTP calls
  - how it syncs when offline

List the boundaries you found, with file:line, before you edit anything.

## 2. Ask the user (one AskUserQuestion call)

- **What costs points, and at what price.** Offer one sensible default per boundary, e.g. "Listening: 1 pt per 3 min" or "Export: 5 pts each".
- **Where the token lives.** Recommend a **server-side proxy** whenever the app has its own server that its clients already talk to. The token never reaches browsers, one pairing covers every device, and the server can enforce the gate too. Otherwise pair each client and keep the token in that client's secret store.

Skip anything the user already answered.

## 3. Add the SDK

Vendor it: copy the files from this skill's `assets/` folder. The SDKs are small, have no dependencies, and aren't published yet.
- **Browser, no bundler:** `assets/bounty.global.js`. It defines `window.BountySDK = {Bounty, Meter, ...}`. Load it before the app's script.
- **ES modules or Node:** `assets/bounty.js` and `assets/bounty.d.ts`.
- **Python:** `assets/bounty_sdk/`, which needs `httpx`. In a single-module app, a thin client using the app's own HTTP helper is fine. Follow `references/api.md`.
- **Other languages** (Kotlin, Swift, Go, Rust): write a small client from `references/api.md`, with the same semantics as the SDK (wallet cache, offline queue with idempotency keys, batched spends).

## 4. Wire it in

Follow `references/patterns.md` for the chosen shape. These rules are not negotiable:

1. **Gate every start path.** That includes resume, autoplay, keyboard shortcuts, remote and native commands, and anything else that starts usage. Missing one leaves a free path around the gate. Check with `bounty.gate()` (allowance first), and charge points with the meter only while `gate.paid` is true.
2. **Meter real use, not wall time**, when the app has a better clock (an audio clock, active-session time). Report it with `bounty.reportUsage(seconds, item)` about once a minute; when paid, also feed `meter.tick(seconds)` (with the price times `priceFactor`).
3. **Stop on exhaustion.** In `onExhausted`, call the app's own pause or stop function, the one that also saves state. Don't only flip a flag.
4. **Flush** on stop, pause, page hide and exit: `meter.flush()` / `meter.stop()`.
5. **Show the reason** with the app's existing message UI: the allowance's `message`, or "Today's time is used up. A short work session in Bounty gives some back." / "Out of Bounty points: finish a task to earn more." Never say "you lost" or "failed". Add an action that opens Bounty if the app supports one.
6. **Unconfigured means ungated.** If Bounty isn't set up or paired, the app behaves exactly as before.
7. **Offline:** the SDK queues spends and usage, and gates on the cached allowance (until `validUntil`) minus queued usage, or the cached balance minus queued spends. If the app has its own offline layer (a service worker, a fetch shim), make it answer the proxy's wallet and spend calls from a local cache and queue, and send the queue on reconnect.
8. **Server-side backstop** (proxy shape): refuse the costly endpoint with HTTP 402 and a readable message while the cached wallet can't spend. Refresh the cache at most every 30 s.
9. **Pairing UI:** a Bounty section in Settings with the server URL, a "Pair" button that shows the 6-digit code and waits for approval, status, balance and "Unpair". Mirror it in the CLI if the app has one.
10. Keep the change **additive**: no breaking API changes, and new settings default to off.

## 5. Test

- Unit-test the gate and the meter against a fake Bounty, using a mock transport or fake `fetch` as in the SDK tests.
- Cover: unconfigured is ungated, exhausted stops (allowance used up, and points at zero), paid only when `gate.paid`, spends and usage are idempotent on retry, offline queues and then flushes once.
- Run the app's full test suite, and fix anything you broke.
- If a Bounty server is reachable, test end to end:
  1. `bounty serve`, then `bounty add "x" -p 1` and `bounty done <id>`.
  2. Pair the app and use it. Speed the meter up with a tiny rate or `flushEvery`, check it stops at 0, then run `bounty history`.

## 6. Hand over

Tell the user:
- how the allowance gates it (turn it on in Bounty's settings, or `bounty recovery set allowanceMode on`), what costs points past it, where the price is set, and how to change it
- how to pair: the app shows a code, and they approve it in Bounty's Apps tab or with `bounty apps approve CODE`
- which paths are gated, and what happens offline

Commit or push only if the user or the repo's rules ask for it.
