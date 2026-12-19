# UX review fixes

A plan to fix every finding of the 2026-12-15 UX review (heuristic markup, five-second test and Black Hat
session, phone at 390px and desktop at 1440px, as "Sam", a non-technical member who wants a nudge, not a
punishment). Each item names the finding, the change, the files and the test. Phases are ordered by harm:
the ones that cost a member points come first.

Decisions (made 2026-12-15):

- A due time already past when it is set warns in quick add and is **never penalized**.
- New members get **7 days without penalties**; misses still show, notify and reach the partner.
- **Red means danger only**: overdue, debt, penalties, destructive actions. The brand diamond stays red.
- **Phones (below 640px)** get a proportional body font, no pane keys and no bracket tags. Desktop keeps
  the terminal look.

Rules that apply throughout (from CLAUDE.md): add migration steps, never edit shipped ones; `/api/v1` and
`/api/summary` stay additive (the Mac menu bar and Android read them); every new route gets a CLI command;
user text through `h()`; new static modules go in `SHELL` in `sw.js`.

---

## Phase 1 — Never punish a member for how they typed (server)

**1.1 Past due times are never penalized.**
Finding: "Clean the kitchen today 6pm" captured at 11:28 PM was charged −15 within a minute.
- `migrations.py`: new step `_late_due` adds `tasks.due_late INTEGER NOT NULL DEFAULT 0`.
- `tasks.create` and `tasks.update` (so every path: quick add, capture, offers, board, bulk, re-plan): set
  `due_late = 1` when the due time being set is at or before now, `0` otherwise. Moving the due later
  clears it.
- `scheduler.py` penalty loop: for a `due_late` task, mark `penalized = 1` with **no ledger entry and no
  failure record**, run `tasks.spawn_next`, and send one notice: "‹title› was already past when you added
  it, so there's no penalty. Pick a new time?" with the re-plan action.
- `tasks.to_dict`: add `dueLate` (additive).
- Tests (`test_api.py`, `test_recovery.py`): create past due → scheduler → balance unchanged, no
  `failures` row, notice sent; create future, let it lapse → penalized as today; edit future → past →
  no penalty; edit past → future → normal again.

**1.2 Quick add warns before saving a past due time.**
- `quick.parse_line`: add `duePast: true` and `suggest` (the same clock time on the next day it is
  still ahead) when the due time it read is before `local_now`.
- `components/quickAdd.js`: when `duePast`, the summary line reads "That was 5 hours ago." with a
  button "Tomorrow, 6:00 PM" that rewrites the due chip; Enter still saves (now penalty-free, 1.1).
- `components/pickers.js` (detail pane date chips): the same note under the date when it is past.
- CLI: `bounty parse` and `bounty add` print the same warning (`--json` gets `duePast`).
- Tests: `test_quick.py` (today 6pm at 23:28 → `duePast`, suggestion tomorrow 18:00);
  `quickline.test.mjs` for the warning render.

**1.3 "In N days" lands at end of day, not at the current clock time.**
Finding: "in 3 days" became Fri 11:28 PM.
- `quick.py`: a relative of whole days or weeks (`in 3 days`, `in a week`, `+3d`) with no clock sets
  the date only, so the time defaults to 23:59 like every other date. Hours and minutes stay exact.
- Tests: `test_quick.py` for `in 3 days`, `+3d`, `in a week`, `in 3 days 6pm`, `in 2 hours`.

**1.4 Seven days without penalties for new members.**
- `recovery.py`: `in_grace(store, user_id, when)` is true while `when < users.created + 7 days`; new setting
  `graceDays` in `recovery.SETTINGS` (default 7, 0–30) so a member or admin can end it early.
- `scheduler.py`: in grace, a lapsed task takes the 1.1 path but **does** record the failure (it is a
  real miss, the partner hears) and says "No penalty: your first week is free. Penalties start on
  ‹date›."
- Today and Points show a calm notice while in grace: "Penalties start on Tue, Dec 22."
- Existing members: grace counts from their real `created`, so only accounts under 7 days old get it.
- CLI: `bounty recovery` shows `graceDays` and the end date.
- Tests: `test_recovery.py`: grace → miss recorded, no ledger entry; day 8 → charged; `graceDays 0`.

**1.5 Whole-point penalties.**
Finding: penalties of −2.5 and −7.5 read as bugs.
- `tasks.py:241` and `:374`: the default penalty is half the points **rounded to a whole point**, at least
  1 (`max(100, round(points / 200) * 100)` in hundredths). Typed penalties are kept as typed.
- No migration of existing tasks (their penalties were shown and accepted).
- Tests: 5p → 3, 15p → 8, 1p → 1.

## Phase 2 — One signal per fact, one name per thing

**2.1 Stop raising six alarms for two unsorted captures.**
- `summary.py`: add `toSort` (captures without points) and `attention` (offers, stuck, partner items:
  things that need a decision). Keep `needsYou` exactly as it is for the Mac menu bar and old clients.
- `app.js`: the bell badge and the status bar show `attention` only; the **Browse tab badge is removed**
  (the bell already says it); the sidebar Needs you badge shows `attention` in the calm style unless
  something is overdue.
- `views/today.js`: the `[!] N things need you` banner appears only when `attention > 0`. Captures to sort
  appear once, as a quiet line "2 to sort in Inbox".
- `views/needs.js`: captures no longer get their own row there; if nothing needs a decision the page says
  "Nothing needs you" with a link to Inbox when `toSort > 0`.
- Inbox keeps its count (`toSort`) in the nav.
- Tests: `test_summary.py` for the new fields; `test_static.py` stays green.

**2.2 "Inbox" means one thing.**
Finding: the Inbox page mixes captures waiting for points with tasks that have no project, and All tasks
has an "INBOX" group.
- Inbox = lines waiting for points (capture). Tasks without a project are grouped as **No project**
  everywhere: All tasks grouping (`views/lists.js`), the Inbox page's second section (renamed "No project
  · N", or moved to its own `#noproject` list linked from Browse), the board column title.
- Inbox page subtitle: "Lines you captured. Give each one points to make it a task."
- Update `GLOSSARY.md` and README "Quick capture" wording.

**2.3 Remove reviewer-era words.**
- `views/lists.js:292`: build the Habits legend from the outcomes present; "✕ rejected" appears only if
  some history has it.
- `components/detail.js:101`: `done` → "Done" (no "Awaiting review"); `rejected` stays for old rows.
- `views/lists.js:255`: Finished reads `approved` and `rejected` only if old rows exist; drop the
  `review` request label.
- Sweep: `grep -rni "review\|approv\|reject" static/` and fix any user-visible text left.

**2.4 Make the effort word read as a label.**
Finding: "POINTS EPIC".
- `components/pickers.js`: the heading is just "Points"; the difficulty moves after the chip row as a
  muted note, "epic effort", so it reads as a description of the chosen value, not part of the label.

## Phase 3 — Red means danger

- `style.css` tokens: add `--action` (primary buttons, selected tab, active day, focus ring) using the
  theme's ink/tertiary colour, and `--points` (point values, earned amounts) using a reward colour
  (amber or the theme's success). `--accent` maps to `--action`. `--bad` stays red.
- Red remains on: overdue dates, `[late]`, debt balance, penalties in history, Delete, the brand diamond,
  and the bell badge only when something is overdue.
- Switch over: `.primary` buttons, tab bar selected state, Upcoming active day, sidebar selection, points
  `30p` on rows, Insights bars (completed = `--action`, missed = red), "Start 5 minutes" and "Re-plan"
  (now `--action`).
- Themes: `lib/theme.js` `themeVars`/`generate` derive `--action` and `--points` for every built-in and
  generated theme; `views/themes.js` previews show them. `theme.test.mjs`: contrast of `--action` on
  surface ≥ 4.5:1 and `--points` ≥ 3:1 for every built-in theme.
- `index.html` `theme-color` unchanged.

## Phase 4 — Phones get a phone look (below 640px)

- `style.css` `@media (max-width: 639px)`:
  - body text uses a proportional system stack (`--tui-font-body: ui-sans-serif, system-ui, …`);
    numbers keep `tabular-nums`; code, the quick-add input and the clock stay mono.
  - `.pane-key { display: none }` in headers and the detail pane.
  - the bracket pseudo-content (`.empty::before`, `.notice.calm::before`, `.link-row.attention::before`,
    `.balance-card .big.neg::before`, `.task.overdue .title::after`) is replaced by plain words or icons:
    "Overdue" tag, an info icon, no "[empty]".
  - the tab bar's `[ + ]` becomes a round plus button.
- Today header: the date and goal ring stack (date on one line: "Tue, Dec 15"); short date format on
  phones.
- Desktop unchanged; check `test_a11y.py` still passes (the bracket text was already `/ ""` for screen
  readers).

## Phase 5 — The task pane and lists

**5.1 Facts and Finish first in the task pane.**
- `components/detail.js` order: title → action row (**Finish**, Start 5 minutes, Re-plan when overdue)
  → Due → Points → Penalty → Priority → Project/labels → the coaching block ("Smallest next step", "When
  and where") collapsed under "Make it easier to start" when empty, open when filled or when the task is
  slipping (`avoidance.py` signal) → repeat, reminders, bundles, comments.
- The sheet header shows the **task title** (truncated) with the status as a small tag, so the name stays
  visible while scrolling. Drop "[3]-" on phones (Phase 4).
- Date picker: hide the separate "6:00 PM" clock chip on phones when the native date-time field shows
  the same value; keep the analog clock behind the chip on desktop.

**5.2 One "Set points" control per captured line.**
Finding: nine buttons and a field per item, two items fill a phone.
- `views/lists.js` `captureRow`: a single chip "Set points" (plus the trash). Tapping opens the existing
  effort scale in a popover on desktop / bottom sheet on phones, with the typed field inside. Keyboard: `p`
  on a focused row opens it.
- Reuse `components/pickers.js` scale; tests in `pickers.test.mjs`.

**5.3 Quick-add chip row shows it scrolls.**
- `components/quickAdd.js`/`style.css`: fade at the right edge of the chip row and wrap to two rows on
  phones wide enough; "More" is always visible.

## Phase 6 — First run and the wallet

**6.1 Say what Bounty is before asking for a password.**
- `index.html` setup mode (`app.js` `showAuth`): under the title, "Finish tasks to earn points. Your
  other apps spend them." Login mode keeps the short hint.

**6.2 A first-day Today that teaches.**
- Empty Today for a member with no tasks ever: three lines (add a task with points, finish it to earn,
  pair an app to spend) with an "Add your first task" button and "Pair an app" link.
- Empty-state copy matches the control on each size: "Press q or tap Add task" on desktop, "Tap + to add
  a task" on phones (`views/today.js`, `lib/common` `empty()`).

**6.3 Goals are opt-in.**
Finding: "0 of 5 today · 0 of 25 this week" before the member chose anything.
- `goals.py`: `DEFAULT_DAILY, DEFAULT_WEEKLY = 0, 0` meaning off; ring and counts hidden when off; a
  quiet "Set a daily goal" link on Habits/Insights instead.
- Migration step `_goals_explicit`: write `goalDaily = 5`, `goalWeekly = 25` for every existing member
  without a setting, so nobody's streak disappears.
- Tests: `test_insights.py`/goals tests for off, on, and migrated members.

**6.4 Don't threaten "locked apps" when there are none.**
- `app.js:156` and Points' balance card: the `[locked]`/`[debt] apps locked` text only when the member has
  at least one paired app (`summary.py` adds `apps` count, additive). With none, a negative balance reads
  "−5 pts" and the card says "Pair an app to spend points."

**6.5 Self-adjusting points is the exception, not the headline.**
- `views/points.js`: the "Adjust your points" form moves below the history behind a link "Correct a
  mistake…"; the reason field becomes required (client and `POST` handler: `ledger.adjust` refuses an
  empty note, `TaskError` 400). CLI `bounty adjust` already takes a note; make it required there too.
- The Apps tab is listed first when the member has paired apps, so "what my points unlock" is visible.
- Tests: `test_api.py` adjust without note → 400.

## Phase 7 — Desktop navigation and settings

**7.1 Shorter, distinct sidebar.**
- `app.js` nav (≈ line 90): group into **Tasks** (Inbox, Today, Upcoming, All tasks), **You** (Points,
  Habits, Insights, Finished), **Together** (Board, Focus together — shown only when the member has a
  partner, contact or shared project, else under Browse). Needs you lives in the header bell only.
- Distinct icons: Board gets a pin/board icon; Points keeps the star.
- Today's "Finished" card stays (it shows today's count); the sidebar entry stays under You.

**7.2 Settings save themselves.**
- `views/settings.js`, `settingsData.js`: text fields save on blur/Enter with a "Saved" toast and inline
  error; remove the per-field Save buttons. Keep explicit buttons only for destructive or multi-field
  actions (change password, import).

**7.3 Row controls say what they do.**
- `components/taskRow.js`: the flag and points cyclers get `title` and a hover affordance ("Priority:
  none — click to raise, right-click to lower"); show the flag only on hover/focus when the priority is
  none, so rows are calmer.

## Phase 8 — Phone discoverability

- Browse: Board, Focus together, Settings and Habits appear in a "More" group at the top level of Browse
  (they're there today but below Projects/Labels/Filters; move them up).
- Gestures: a one-time hint card the first time a member opens a list with 3+ tasks on a touch device:
  "Swipe left for actions, hold to drag, flick points down to lower" (dismissed forever, stored as a
  user setting so it doesn't repeat on other devices).
- Upcoming week strip: dots get an `aria-label` and a legend tap ("3 tasks").

## Phase 9 — Check it with people

- Rerun the screenshot walk (`scratchpad` Playwright script, to be moved to `scripts/ux_walk.mjs`) at
  390px and 1440px, light and dark, and compare.
- Quick-and-dirty usability test with 3 people who've never seen Bounty: add a task for tonight, finish
  it, find out why your apps are locked. Fix what trips them, then test again with two more.
- Five-second test on Login, Today (phone) and Points: a newcomer should be able to say "earn points
  with tasks, spend them on apps".

## Before each phase is committed

```sh
cd server && uv run pytest -q
cd ../sdk/python && uv run pytest -q
cd ../js && npm test
cd ../.. && scripts/sync-skill-assets.sh --check
```

Phases 1 and 6.3 touch the schema (two migration steps); 2.1, 6.4 add `/api/summary` fields (additive). No
`/api/v1` change, so no SDK change; `test_sdk_parity.py` should stay green. The Mac and Android shells need
no change (they show the web app and read `needsYou`, which keeps its meaning).
