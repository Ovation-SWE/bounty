# Bounty

A todo app where finishing tasks earns points, and your other apps cost points to use.

Put a bounty on each task ("Clean the kitchen: 30 points"). Check it off and the points are yours. Apps you pair with Bounty spend them: with [Narrate](../narrate), 30 points buy 90 minutes of audiobooks. When the points run out, the apps stop until you earn more.

- **Todo:** custom points per task, due dates with reminders, penalties for missing them, repeating tasks and habits, projects and tags.
- **Accountability partner:** someone you trust reviews what you check off. Points are paid right away, and a rejection takes them back.
- **Offers:** your partner, or anyone with an invite link you made, can offer you a task. It joins your list only when you accept it, and only your partner can attach a penalty.
- **Debt:** penalties and rejections can take your balance below zero. Every paired app stays locked until you're back above zero.
- **Apps own their prices.** Each app decides what costs points and how much. Bounty is the wallet.
- **Self-hosted:** one small server (Mac or NAS) with SQLite. Your partner reaches it over Tailscale.
- **Everywhere:** a web app (installable PWA), an Android app, the `bounty` CLI, and notifications by web push, Android or [ntfy](https://ntfy.sh).

## Features

**Tasks**
- A custom point value per task, with notes, a project and tags.
- Due times, with a reminder before they pass (default 60 minutes).
- A penalty per task, charged once when it goes overdue. It defaults to half the points.
- Repeat rules: `daily`, `every:N`, `weekly:MO,WE` and `monthly:D`. The next one is created when an occurrence is done or missed.
- Undo a check-off while it awaits review.
- Streaks for repeating tasks, visible to you and your partner: the current and best streak, "9 of the last 10", and a dot per occurrence (on time, late, missed, rejected).
- Capture from anywhere: press `q` or `c` in the web app (Ctrl/Cmd+K opens search and commands), use the installed app's "Capture" shortcut, or on Android share text to Bounty or use the launcher shortcut. Offline captures queue on the device and sync later without duplicates.
- One-line capture: `gym mon wed fri 6pm 40p #health` becomes a weekly task worth 40 points. The server reads it, so the web app, the CLI and Android agree. A line without points waits in an inbox until you set them. See [Quick capture](#quick-capture).

**Points**
- An append-only ledger: earn, revoke, penalty, spend and adjust. The balance is the sum, and mistakes are fixed with new entries.
- Debt is allowed. At a balance of 0 or less, paired apps must stop paid usage.
- Points under review show separately from the balance.

**People**
- An optional accountability partner who approves or rejects finished tasks (a rejection takes the points back) and gives bonuses or fines.
- Loophole-proof penalties: with a partner, easing a task's penalty (a lower penalty, a later due time, a changed or removed repeat, or deleting it) becomes a change request the partner approves. Making a task stricter is free, and so are the first 10 minutes after you create it.
- Offers: the partner, or anyone with an invite link, can propose a task. You accept or decline each one, and only the partner can attach a penalty.

**Apps**
- Pair an app with a 6-digit code you approve, and revoke it any time.
- Spends are always recorded, even below zero, and retries count once (`idem_key`).
- JavaScript and Python SDKs, a Claude Code skill that wires Bounty into an app, and an OpenAPI contract.

**Everywhere**
- A web app (installable PWA), an Android app, and a `bounty` CLI with `--json` output for every feature.
- Notifications by web push, Android and ntfy.
- Optional AI with your own Claude API key: free text or voice into proposed tasks, and lists asked for in plain English. Off until you add a key, and you see exactly what's sent first.

## Quick capture

Press + (or `q`) and type a line (or `bounty inbox add ...`). A word counts only when it matches exactly, so everything else stays in the title. Chips under the line show how it will be read; tap one to adjust it in the full form, and `bounty parse ...` does the same from the CLI.

| Write | Meaning |
|---|---|
| `40p`, `40pts` | points. A line with points becomes a task right away; without them it waits in the inbox. |
| `!8` | penalty if missed |
| `#tag`, `@project` | tags and a project |
| `6pm`, `6:30pm`, `18:00`, `noon` | time of day (default 23:59) |
| `today`, `tomorrow`, `fri`, `2026-12-24`, `12/24`, `+2h` | when. A weekday means the next one. |
| `daily`, `every 2 days`, `every tue`, `weekly`, `monthly`, `weekly:MO,WE`, `monthly:15` | repeat |
| `mon wed fri` | two or more weekdays repeat weekly on those days |

Times are read in your timezone setting. To keep a line exactly as typed, use `bounty inbox add --literal`.

## Capture from anywhere

| Where | How |
|---|---|
| Web app (desktop) | `q` or `c` opens quick add, `/` or Ctrl/Cmd+K searches, `g t` / `g u` / `g n` go to Today, Upcoming, Needs you. `?` lists them all. |
| Installed web app | The "Capture" app shortcut opens `/#capture`, and Share > Bounty hands over text where the browser supports share targets. |
| Android | Share text to **Bounty** from any app, or use the **Capture** launcher shortcut (long-press the icon; drag it out to pin it). No need to open Bounty first. |
| Terminal | `bounty inbox add ...` |

**Offline:** every capture is saved on the device first, with an `idem_key` and the time you typed it, then sent when Bounty is reachable. Retries count once, and "tomorrow" means the day after you typed it, not the day it synced.
- Web: a queue in the browser, sent on reconnect or every 30 seconds. The page itself loads offline only over https or localhost, because browsers allow service workers only there.
- Android: a background job that waits for a connection, so it works with the app closed and over plain http. If you're logged out it tells you.
- CLI: unsent lines wait in `~/.config/bounty/queue.json`. They go out before your next `inbox add`, or with `bounty inbox sync`.

A global shortcut that works outside the browser isn't something a web page can register. Bind `bounty inbox add` in your launcher instead (Raycast, Alfred, a macOS Shortcut).

## AI (optional)

Off until you add a Claude API key (from the Anthropic Console) in Settings › AI, or with `bounty ai key set`. The model runs at Anthropic, not on your server. While AI is off, Bounty never contacts Anthropic and no AI buttons appear.

- **Assist:** type or say something like "renew my passport before March, call mom on Sunday, gym three times a week" and press **Assist** in quick add. Claude proposes one quick-add line per task, Bounty reads each line with its own parser, and you tick the ones to keep. Lines with points become tasks; the rest wait in your inbox. Claude never adds points you didn't say.
- **Voice:** where the browser can transcribe speech, quick add shows a microphone. The browser does the transcription (Chrome uses Google's servers for it), then the text goes to Assist.
- **Ask AI:** in search (Cmd/Ctrl+K), type "overdue work tasks" or "everything tagged errand this week" and choose **Ask AI**. Claude turns it into a task query and you see the matches.

**What is sent:** only when you use one of these: the text you typed or said, the current date and time, your timezone, and the names of your projects and tags. Never your tasks, notes, points or history. Before each call you see the exact request ("This is what will be sent to Anthropic"); a checkbox skips that on the device from then on. Your key is stored on your server, is never shown again or included in any response, and is never logged.

**Model:** Claude Haiku 5.5 by default (fast and cheap); Sonnet 5.5 and Opus 5.5 are options.

**Turn it off:** Settings › AI › Remove key, or `bounty ai key clear`.

```sh
echo "$KEY" | bounty ai key set          # or run it and paste the key at the prompt
bounty ai status
bounty ai test                            # one free call that checks the key
bounty ai assist "call mom sunday and gym 3x a week" --preview   # what would be sent; sends nothing
bounty ai assist "call mom sunday and gym 3x a week" --add       # capture the proposals
bounty ai filter "overdue work tasks"
bounty ai key clear
```

## Repository

| Path | What |
|---|---|
| `server/` | The Bounty server (FastAPI + SQLite), the web app (`src/bounty/static`) and the `bounty` CLI |
| `sdk/openapi.yaml` | The app API contract: pairing, wallet, spend |
| `sdk/js/` | JavaScript SDK (`@bounty/sdk`): zero dependencies, ES module and a `window.BountySDK` build |
| `sdk/python/` | Python SDK (`bounty-sdk`, needs httpx) |
| `skills/bounty-integrate/` | Claude Code skill that adds Bounty to any app's source code |
| `android/` | Android app: the web app plus notifications with the app closed |
| `deploy/` | Dockerfile and docker-compose for a NAS |

## Run it

```sh
cd server
uv run bounty serve --host 0.0.0.0        # http://<this machine>:8777; data in ~/.bounty (or --data DIR)
```

Open it in a browser and create the owner account, or run `uv run bounty setup NAME`. On a NAS, use `deploy/docker-compose.yml`. GitHub Actions builds the image to `ghcr.io/<owner>/bounty`.

**Your partner.** Add them in Settings › Partner and invites (or `bounty partner add NAME`), and invite them to your tailnet. They open `http://<machine>:8777` and log in. Tailscale and Mullvad can run side by side, and Tailscale also offers Mullvad exit nodes.

**Notifications.**
- **ntfy:** set your topic and your partner's under Settings › Notifications, and subscribe in the ntfy app. Delivery is instant and works anywhere.
- **Web push:** Settings › "Enable notifications on this device". Browsers allow it only over HTTPS or on localhost. `tailscale serve --bg 8777` gives you HTTPS on your tailnet.
- **Android app:** checks every 15 minutes, using your login.

**Android.** `cd android && ./gradlew assembleRelease` (it needs a JDK: `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"`), then install `app/build/outputs/apk/release/app-release.apk`. It asks for your server's address once.

## The CLI

```sh
bounty login me --url http://nas:8777
bounty add "Clean the kitchen" -p 30 --due "today 20:00" --project Home -t chore
bounty add "Gym" -p 40 --due "tomorrow 18:00" --repeat weekly:MO,WE,FR --penalty 20
bounty ls                       # open and awaiting-review tasks (--all, --project, --tag, --search)
bounty done 12                  # check it off: +30 points
bounty undo 12                  # while it's awaiting review
bounty balance                  # Balance: 30 pts (30 awaiting review)
bounty history
bounty review ls | approve 12 | reject 12 --note "kitchen still a mess"   # the partner
bounty edit 7 --penalty 0 | rm 7      # with a partner these become requests; the task stays as it was
bounty streaks                                                                # how each repeating task is going
bounty changes ls | approve 3 | deny 3 --note "no" | cancel 3                # the partner decides
bounty inbox add gym mon wed fri 6pm 40p #health                              # one line: a repeating task
bounty inbox sync                                                             # send captures saved while offline
bounty inbox add call the dentist                                             # capture now, no points yet
bounty inbox ls | file 4 -p 10 --due "tomorrow 9:00" | rm 4                  # decide later
bounty offers send "Walk the dog" -p 20 --penalty 8                          # the partner: offer a task
bounty offers ls | accept 3 -p 25 | decline 3 --note "not this week"          # you answer
bounty invites add Sam                                                        # a link anyone can use to offer you tasks
bounty adjust -- -10 "skipped the gym"                                   # the partner: a fine or a bonus
bounty apps ls | approve 123456 | revoke 2
bounty settings set ntfyOwnerTopic my-long-random-topic
```

`--json` prints one JSON document for scripts and agents. `BOUNTY_URL`, `BOUNTY_TOKEN` and `BOUNTY_PASSWORD` override the saved login.

Due times accept ISO 8601, `+30m`, `+2h`, `+3d`, `today 18:00` or `tomorrow 9:00`. Repeat rules are `daily`, `every:N`, `weekly:MO,WE,FR` and `monthly:15`. A task's penalty defaults to half its points, and it's charged once if the task goes overdue.

## Add Bounty to an app

**With Claude Code:** install the skill, then ask Claude to "integrate Bounty" in the app's repository.

```
/plugin marketplace add /path/to/bounty
/plugin install bounty@bounty
```

The skill:
1. Finds where usage starts, ticks and stops.
2. Asks you what should cost points.
3. Vendors the SDK and gates every start path.
4. Meters real use, and adds pairing, a settings section and offline handling.
5. Runs the app's tests.

**By hand:**

```js
import { Bounty, Meter } from "./bounty.js";   // or <script src="bounty.global.js"> → window.BountySDK

const bounty = new Bounty({ url: "http://nas:8777", token, storage: localStorage, device: "phone" });
const p = await bounty.pair("My App");          // once: show p.code, approve it in Bounty
token = await p.wait();                         // keep it with your secrets

const meter = new Meter(bounty, { minutesPerPoint: 3, item: "listening", onExhausted: pausePlayback });
if (await meter.start()) play();                // refuses (and calls onExhausted) at 0 points
meter.tick(5);                                  // or let start()/update()/stop() use wall time
await meter.stop();                             // spends what's owed
```

```python
from bounty_sdk import Bounty, FileStore
bounty = Bounty("http://nas:8777", token, store=FileStore("~/.myapp/bounty.json"))
if not bounty.can_spend():
    raise SystemExit("Out of Bounty points: finish a task to earn more.")
bounty.spend(5, "export: report.pdf")
```

**How the SDK behaves:**
- **Batched spends.** Spends go out about once a minute, each with an idempotency key, so a retry never double-charges.
- **Offline.** Spends queue, and the gate uses the last balance minus what's queued. They're sent when the app reconnects.
- **Proxy mode.** An app with its own server can keep the token there: `prefix: "/api/yourapp/bounty", auth: false` (see `skills/bounty-integrate/references/api.md`).

## Develop

```sh
cd server && uv run pytest                  # server, ledger, scheduler, CLI
cd sdk/python && uv run pytest              # SDK against a real in-process server
cd sdk/js && npm test
scripts/sync-skill-assets.sh                # after changing an SDK (CI checks with --check)
```
