# CLAUDE.md

Bounty is a self-hosted todo app whose points pay for time in other apps. Read `README.md` for what it does and `GLOSSARY.md` for the terms.

## Layout

- `server/`: the Python package `bounty`.
  - `app.py`: routes.
  - `db.py`: SQLite schema; points are stored as integer hundredths.
  - `ledger.py`: append-only entries; the balance is their sum.
  - `tasks.py`: the task lifecycle.
  - `quick.py`: the one-line task parser, the one place that reads "gym mon wed fri 6pm 40p".
  - `streaks.py`: streaks and history per repeating task, read from the tasks.
  - `changes.py`: edits that ease a penalty wait for the partner. Route every owner edit and delete through it, not `tasks.update` / `tasks.delete` directly.
  - `inbox.py`: quick capture, filed into tasks once the owner sets points.
  - `offers.py`: offers from the partner and invite links, accepted into tasks.
  - `recur.py`: repeat rules.
  - `scheduler.py`: penalties, reminders and the next round of repeating tasks, once a minute.
  - `apps.py`: pairing and spends.
  - `auth.py`: users, sessions, tokens.
  - `notify.py`: ntfy, web push and stored notifications.
  - `cli.py`: the `bounty` CLI.
  - `static/`: the web app (plain ES modules, no build step).
- `sdk/openapi.yaml`: the app-facing contract. `sdk/js` and `sdk/python` implement it with **identical semantics**. Change both together, with tests.
- `skills/bounty-integrate/`: the Claude Code skill. `assets/` is a generated copy of the SDKs: run `scripts/sync-skill-assets.sh` after any SDK change.
- `android/`: a WebView shell with a WorkManager notification poller. Build it with `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"`.

## Rules

- **The ledger is append-only.** Fix mistakes with new entries (`revoke`, `adjust`), never by editing or deleting old ones. Every write that can be retried carries an `idem_key`.
- **Apps own prices.** Bounty never learns what an app sells, only `{points, item}`.
- **Spends are always accepted**, even when they push the balance below zero. Only apps gate usage. Offline usage has already happened.
- **The `/api/v1` API stays additive.** Phones and apps lag behind, so add fields and endpoints rather than changing existing ones. Raise `API_VERSION` only for a change old SDKs can't read.
- **App tokens (`bty_app_`) only reach `/api/v1`. User tokens (`bty_usr_`) only reach `/api/*`. Invite tokens (`bty_inv_`) only reach `/api/inbox/{token}`.**
- **Only the partner can attach a penalty to an offer.** Offers never touch the ledger or the task list until the owner accepts.
- **CLI parity.** Every user-facing feature in the web app has a `bounty` command, with `--json` output (one document on stdout).
- **User text goes through `textContent`** in the web app (the `h()` helper). Never use `innerHTML` with data.

## Before you commit

```sh
cd server && uv run pytest -q
cd ../sdk/python && uv run pytest -q
cd ../js && npm test
cd ../.. && scripts/sync-skill-assets.sh --check
```
