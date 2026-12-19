# CLAUDE.md

Bounty is a self-hosted todo app whose points pay for time in other apps. Read `README.md` for what it does and `GLOSSARY.md` for the terms.

## Layout

- `server/`: the Python package `bounty`.
  - `app.py`: routes.
  - `db.py`: the SQLite store; points are stored as integer hundredths.
  - `migrations.py`: schema changes as numbered steps (`PRAGMA user_version`). Add a step; never edit a shipped one or `db_schema.py`.
  - `summary.py`: `GET /api/summary`, the wallet and every count the app's chrome shows, in one call. Its `rev` moves on any write.
  - `members.py`: members, the admin, accountability partners (`partners`: one per member, no powers, `accepted` once they agree; `partner_of` is accepted only), contacts (who may offer you tasks; `may_offer`), blocks (`blocked_either`; `find(store, who, viewer)` hides closed and blocked accounts), the member list (`memberList`: all or connected) and who may see whose data (`target`, `can_view`: only your own). Every owned row has a `user_id`; filter every query by it.
  - `failures.py`: the append-only `failures` table (a missed task: the scheduler's penalty, or deleting an overdue task), its partner notice, `/api/failures` and the partner's feed (`/api/partner/failures`: non-private misses, the ones the partner gave first, plus `postponed`: open tasks moved later 2+ times in 14 days, with one notice at 3, `signal_postponed`, from `edits.edit`). A task labelled `private` (any case) at the time of the miss stays hidden.
  - `sharing.py`: shared projects (`project_members`; the owner is `projects.user_id`). Members put their own tasks in one (`tasks._place` asks `sharing.usable`) and read everyone's there (`view`, never private ones); each task stays its member's. Offers with `projectId` between members of one need no contact. `/api/projects/{id}/shared`, `/members`.
  - `board.py`: the bounty board (`posts`): a task for anyone allowed to claim it (who `may_offer` lets the poster reach, or a shared project's members); the first claim makes it a task on the claimer's list, given by the poster. `/api/board`.
  - `together_cli.py`: `bounty share`, `board`, `focus`, `postponed`.
  - `ledger.py`: append-only entries; a member's balance is the sum of their own entries.
  - `tasks.py`: the task lifecycle (`complete` sends the giver a receipt, `receipt`), and where a task sits (project, section, parent; `_place`). `project` and `tags` columns keep the names of its project and labels in step, for older readers.
  - `projects.py`: projects (nested), sections, `GET /api/structure` and `POST /api/tasks/{id}/move` (a `router(store, current_user)`, like `data_api.py`).
  - `labels.py`: labels and `task_labels`; keeps `tasks.tags` in step.
  - `quick.py`: the one-line task parser, the one place that reads "gym mon wed fri 6pm 40p".
  - `streaks.py`: streaks and history per repeating task, read from the tasks.
  - `goals.py`: daily/weekly goals, days off and vacations, goal streaks, the "goal reached" notification (from the scheduler). Goals and weekdays off are `user_settings`; vacations a table. `day_sql` turns a stored UTC time into the member's local date in SQL (DST-exact); use it for anything counted per day.
  - `insights.py`: `GET /api/insights` (productivity), `/api/insights/projects/{id}` and the `/api/goals` routes (a `router(store, current_user)`). SQL aggregation only; `scripts/bench.py` times it. CLI: `insights_cli.py`.
  - `edits.py`: every task edit and delete from a route (`edit`, `delete`), not `tasks.update` / `tasks.delete` directly. Edits apply at once; deleting an open, overdue task records a failure first. (The old `changes` table keeps retired change requests.)
  - `comments.py`, `attachments.py`, `activity.py`: what hangs off a task, mounted by `extras_api.py` (CLI: `cli_extras.py`). Access follows the task (its member only). Attachments are files under `$BOUNTY_FILES_DIR` or `<data>/files`, named by SHA-256 (never by the uploaded name), streamed to disk, always served as a download with `nosniff`; they aren't in the SQLite backups. The activity log is append-only (triggers refuse UPDATE/DELETE); hook new lifecycle events with one `activity.record(...)` line.
  - `filters.py`: the filter language (parsed into parameterised SQL; never put user text in SQL), saved filters, FTS5 search (`task_fts`, kept in step by triggers; LIKE fallback without FTS5) and the `layout` values. `bulk.py`: `POST /api/tasks/bulk`, each task through `tasks.complete` / `edits.py`. CLI: `filter_cli.py` (`filter`, `search`, `bulk`, `layout`).
  - `inbox.py`: quick capture, filed into tasks once the member sets points.
  - `offers.py`: offers from other members and invite links, accepted into tasks.
  - `recur.py`: repeat rules.
  - `scheduler.py`: penalties, the default "due soon" reminder and the next round of repeating tasks, once a minute, per member.
  - `reminders.py`: a task's own reminders (absolute, relative, location), their routes and their firing (`fire_due`, by an indexed `next_fire_at`; claimed before sending, so never twice). Location reminders are fired only by the Android app. `tasks.update` re-arms them when the due time moves; `tasks.spawn_next` copies them to the next round. `remind_cli.py` is `bounty remind`.
  - `apps.py`: pairing and spends. An app belongs to the member who approved it.
  - `auth.py`: users, sessions, tokens.
  - `signup.py`: members signing themselves up, as the admin's `signup` setting allows (open, invite, closed), and single-use join links.
  - `accounts.py`: password change and reset links, sign-ins (`sessions`; idle ones expire in `auth.user_for`), closing and reopening accounts (`users.disabled`: `notify.send`, the scheduler and `apps.app_for` skip closed accounts), deleting an empty one, handing over the admin role, renaming, and a member's own export from a backup. Several accounts on one device (`/api/device/*`, two cookies) are in `app.py`. `throttle.py`: in-memory attempt limits for login, sign-up, reset links and password checks.
  - `notify.py`: ntfy, web push and stored notifications, addressed to a member. `extra` carries a reminder's task and actions to web push (the service worker's Complete / Snooze buttons); ntfy gets only a `view` action, never a token.
  - Pressure and recovery (`docs/pressure-and-recovery-spec.md`; settings in `recovery.SETTINGS`, CLI in `recovery_cli.py`):
    - `recovery.py`: the settings (`GET/PUT /api/allowance/settings`), fresh-start landmarks, the rescue window (`in_rescue`: the scheduler sends one soft notice instead of the penalty) and re-plan (`/api/tasks/{id}/replan`, through `edits.edit`).
    - `comeback.py`: `users.last_active` (`touch`, on writes only, at most hourly), welcome-back and the fresh start (`/api/comeback`), the gentle nudge and the weekly plan prompt (scheduler), `/api/week/plan`.
    - `work.py`: work sessions (`/api/tasks/{id}/start`, `/api/work/*`), one running per member; finished minutes add to `tasks.worked_min` and call `allowance.relieve`. Never the ledger. Focus together: `together` sessions are seen (never their task) and joined (`/api/focus`) by `members.connected` people; `group_id` is the first session's id.
    - `avoidance.py`: slipping-task signals and cards (`/api/avoidance`), "I'm stuck" (`stuck` table, `/api/tasks/{id}/stuck`, `/api/stuck`; tells the partner; the member resolves it).
    - `pressure.py`: the pure pressure model (`compute(items, settings, now, calendar)`), no I/O; property tests in `tests/test_pressure.py`, replayed on real history by `scripts/pressure_sim.py`. Finishing, more capacity or a later due must never lower the allowance.
    - `allowance.py`: the daily budget (`allowance_days`: rises within a day, falls at most `maxDropPerDay` across days; `snapshot` kept for calibration), pauses, usage, the heads-up (scheduler), `/api/allowance`, `/api/pause`, and for apps `/api/v1/allowance` (never task titles) and `/api/v1/usage`. `app_wallet` makes the v1 wallet's `canSpend` follow the gate when the allowance is on.
    - `bundles.py`: temptation bundles (`/api/tasks/{id}/bundles`, `/api/bundles/{id}`): an app's item is free while a work session on the task runs (`open_now` for `/api/v1/allowance`, `is_free` marks `usage.free`).
  - `ai.py`: the optional Claude API features (Assist, Filter Assist, First step), off until the owner sets a key. Raw `httpx` with a `transport` hook; tests mock it and never call Anthropic. Every call supports `preview`. Assist answers in quick-add lines that `quick.py` reads; it never creates tasks. The key (`aiKey` in `ai.SECRET_SETTINGS`) is never returned, exported or logged. Access rules live in `ai.may_configure` / `ai.may_use`.
  - `cli.py`: the `bounty` CLI.
  - `static/`: the web app (plain ES modules, no build step). `app.js` is the shell; `lib/` holds the API client, state, router and helpers (`h()`, `fill()`); `components/` the task row, detail pane, quick add, command palette and repeat picker; `views/` one file per screen. Add every new module to `SHELL` in `sw.js` (`tests/test_static.py` checks). `lib/select.js` (multi-select, bulk bar), `lib/dnd.js` (drag and drop for mouse and touch: the task becomes a ball, `components/dock.js` opens drop targets, a drop across another task nests it, plus `data-drop` targets), `components/pickers.js` (chips, cyclers, the analog clock: the detail pane's tap-first fields) and `components/layouts.js` (board, calendar) serve projects and filters (`views/filter.js`). `capture-queue.js` is the offline capture queue; its tests are `tests/capture_queue.test.mjs` (run by pytest when node is installed). Pressure and recovery: `components/replan.js` (the re-plan dialog, `#replan-<id>`), `components/comeback.js` (welcome-back), `components/work.js` (Start buttons, the `#workBar` timer), `components/avoidance.js` (the card on Today, I'm stuck), `views/plan.js` (the week), `views/allowance.js` (the allowance and the Settings › Pressure and recovery page), `components/bundles.js` (bundles in the task pane). Working together: `components/team.js` (a shared project's panel, the share and "task for the team" dialogs, board rows), `views/board.js`, `views/focus.js`. A project shared with you is routed as `#project/id:<n>` (`projectArg`), since its name may clash with yours.
- `macos/`: the Mac app (SwiftUI, a Swift package; `scripts/build.sh` wraps it into `Bounty.app`). A WKWebView of the web app plus `Notifier.swift` (polls `/api/notifications` every minute; Complete / Snooze, the same calls as `sw.js` `act()`), the menu bar (`/api/summary`), ⌃⌥B capture (`QuickCapture.swift`) through an offline queue (`Capture.swift`, `/api/capture` with `idem_key` and `at`). Native calls use the web view's session cookie (`API.swift`), never a stored token. The page sees `window.BountyMac` (like `window.BountyAndroid`) and a `SpeechRecognition` backed by `Speech.swift` (Apple's recognizer; WKWebView has none). `Updater.swift`: each launch installs the newest `mac-1.<build>` GitHub release (`mac-version.json`, sha256 and signature checked) and restarts; `.github/workflows/mac.yml` publishes them, never as "latest" (that's Android's channel). The build number is the commit count. Tests: `cd macos && swift test`.
- `scripts/bench.py`: seeds ~20k tasks and times the app's calls. Run it on the NAS for real numbers.
- `scripts/pressure_sim.py`: replays a member's tasks day by day through `pressure.py` (read-only), with the constants as flags.
- `sdk/openapi.yaml`: the app-facing contract. `sdk/js` and `sdk/python` implement it with **identical semantics**. Change both together, with tests.
- `skills/bounty-integrate/`: the Claude Code skill. `assets/` is a generated copy of the SDKs: run `scripts/sync-skill-assets.sh` after any SDK change.
- `android/`: a WebView shell with a WorkManager notification poller, plus native capture (share target, launcher shortcut, `Capture.kt` queue) place reminders (`Places.kt`: Play Services geofences, `play-services-location`), and Complete / Snooze buttons on reminder notifications (`Actions.kt`: the same calls as `sw.js` `act()`, with the session cookie, from WorkManager), and self-updates (`Updater.kt`: `version.json` and `bounty.apk` from the latest GitHub release, built and signed by `.github/workflows/android.yml`; installed with PackageInstaller). Release builds are signed with the key in `android/keystore.properties` or the `BOUNTY_KEYSTORE*` env vars, never the debug key, so updates install over each other. Build it with `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"`.

## Rules

- **The ledger is append-only.** Fix mistakes with new entries (`revoke`, `adjust`), never by editing or deleting old ones. Every write that can be retried carries an `idem_key`.
- **Apps own prices.** Bounty never learns what an app sells, only `{points, item}`.
- **Spends are always accepted**, even when they push the balance below zero. Only apps gate usage. Offline usage has already happened.
- **The `/api/v1` API stays additive.** Phones and apps lag behind, so add fields and endpoints rather than changing existing ones. Raise `API_VERSION` only for a change old SDKs can't read.
- **App tokens (`bty_app_`) only reach `/api/v1`. User tokens (`bty_usr_`) only reach `/api/*`. Invite tokens (`bty_inv_`) only reach `/api/inbox/{token}`. Join tokens (`bty_join_`) only reach `/api/signup`. Reset tokens (`bty_reset_`) only reach `/api/password/reset`.**
- **Wallets are separate.** A member sees and changes only their own data. There are no reviewers and no powers over another member. An accountability partner sees only the partner's feed of failures and postponements (never tasks labelled `private`). The members of a shared project see the tasks in it (not private ones), read-only. Reads still accept `member` for old clients, only as yourself; writes check access by the row's `user_id`.
- **Offers need permission.** A member can offer you tasks (or reach you with a board post) only if you added them as a contact, or they're your partner, or (offers in it, its posts) you share a project with them. A sender's points and penalty are a suggestion the recipient can change on accept; an invite-link offer can't carry a penalty. Offers never touch the ledger or the task list until the recipient accepts.
- **CLI parity.** Every user-facing feature in the web app has a `bounty` command, with `--json` output (one document on stdout). `tests/test_cli_parity.py` fails on any `/api` route not mapped to a command (or listed, with the reason, in `NOT_CLI`). `tests/test_sdk_parity.py` checks `sdk/openapi.yaml` against the server's `/api/v1` and that both SDKs call the same endpoints.
- **User text goes through `textContent`** in the web app (the `h()` helper). Never use `innerHTML` with data.

## Before you commit

```sh
cd server && uv run pytest -q
cd ../sdk/python && uv run pytest -q
cd ../js && npm test
cd ../.. && scripts/sync-skill-assets.sh --check
cd macos && swift test   # when macos/ changed
```
