# Pressure and recovery: spec

Status: draft for implementation, written 2026-12-11. Base branch: `todoist-parity` (all ten Todoist-parity phases are on it; not pushed, not merged to `main`).

> **Since 2026-12-12 (branch `group-features`) there are no reviewers.** Read "reviewer" below as the member's accountability partner, who has no powers: edits (re-plans included) apply at once through `edits.py` (`changes.py` is gone), `rescueHours` is the member's own setting, the pause tells nobody, reads are your own data only, and "I'm stuck" notifies the partner, while the member resolves it. A miss past the rescue window is a failure (`failures.py`) the partner hears about unless the task is labelled `private`.

Bounty today enforces behaviour with points: a penalty when a task goes overdue, debt, and every paired app locked at a balance of 0 or below. This spec adds a second mechanism that works on the member's **circumstances** instead of their balance, and it is built for someone whose habit, when something goes wrong, is to dismiss it and stop looking. Points, penalties and the ledger stay, as a lesser feature.

## 0. How to use this document

You are the implementing agent.

- Read `CLAUDE.md`, `GLOSSARY.md` and `README.md` first. Their rules win. This spec changes none of them (section 3 lists the ones that matter most).
- I wrote this from reading the module headers, not every function. **Verify every module, column and function named here before relying on it**, and adapt to what the code actually does. If the code contradicts the spec, keep the intent in section 1 and tell the user what you changed.
- Build in phase order (P0 to P7). P1 to P4 are independent once P0 is in. Each phase ships on its own: all four pre-commit checks green (`CLAUDE.md`, "Before you commit"), then one commit. If you run phases in parallel worktrees, append migration steps in merge order, as before.
- Items marked **DECISION** are the user's to make. Build the stated default behind a setting, don't choose silently, and list each one in your final report.
- Don't build what a phase doesn't list. Section 15 says what is out of scope.

## 1. Design basis

The user's pattern: when something goes wrong, they dismiss themselves from the problem and ignore it. The leverage points are therefore (a) the moment after a lapse, (b) the cost of starting, and (c) the app itself becoming something they avoid opening. A penalty and a lock make (a) and (c) worse.

Principles. Every feature must follow them; when a detail is ambiguous, pick the reading that satisfies them.

1. **A lapse always has a cheap, non-shaming way back.** One tap to re-plan, wording about the task and not the person.
2. **Starting costs almost nothing.** A first step of a few minutes, a five-minute start with permission to stop.
3. **Pressure shapes circumstances, never arrives as a surprise loss.** Every decrease of the allowance is forecast ahead, and every decrease has a visible way to earn it back.
4. **Dread earns help, not weight.** A task the member finds aversive never raises the pressure. It triggers support.
5. **There is always an escape valve.** A "hard week" pause, so a bad stretch doesn't end in abandoning the app.
6. **Everything is explainable.** Any number the member sees can be traced to named tasks.
7. **The app stays pleasant to open.** After an absence it never greets the member with a wall of overdue items.

Research behind this (abstract-level reading; effects are small to medium, mostly student or non-clinical samples, some correlational):

| Idea | Used in | Source |
|---|---|---|
| Procrastination as avoidant coping and short-term mood repair; task aversiveness is a strong predictor | P4 dread and avoidance help | [Sirois & Pychyl 2013](https://eprints.whiterose.ac.uk/91793/1/Compass), [Steel 2007](https://stafforini.com/works/steel-2007-nature-procrastination-metaanalytic/) |
| A lapse spirals into giving up (what-the-hell effect); shame drives withdrawal, guilt drives repair | P1 rescue, P2 welcome-back | [overview](https://more.efpsa.org/rpblog/?p=1172), [Tangney et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC3083636) |
| Self-forgiveness after procrastinating predicts less procrastination next time (heavy procrastinators; self-report, correlational) | P1 wording | [Wohl, Pychyl & Bennett 2010](https://bps.org.uk/research-digest/cure-procrastination-forgive-yourself) |
| Act first, in small steps (behavioural activation) | P3 | [overview](https://ictp.uw.edu/wp-content/uploads/2024/03/UWPACC_Behavioral_Activation_Kari_Stephens_MD_2018_06_21.pdf) |
| If-then plans, d about 0.65, mainly for goals the person already wants; obstacle planning adds a small effect (g about 0.3) | P4 cues | [Gollwitzer & Sheeran 2006](https://www.socmot.uni-konstanz.de/publications/implementation-intentions-and-goal-achievement-meta-analysis-effects-and-processes), [MCII meta-analysis](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC8149892/) |
| Fresh-start landmarks raise goal pursuit (correlational field data) | P2 fresh start | [Dai, Milkman & Riis 2014](https://faculty.wharton.upenn.edu/wp-content/uploads/2014/06/Dai_Fresh_Start_2014_Mgmt_Sci.pdf) |
| Temptation bundling, about 10 to 14% more gym visits, faded after the study | P6 | [Milkman, Minson & Volpp 2014](https://pubmed.ncbi.nlm.nih.gov/25843979/) |
| Visible progress raises effort (loyalty-card studies; transfer to tasks unproven) | P5 explainer, later | [Nunes & Drèze 2006](https://econpapers.repec.org/RePEc:oup:jconrs:v:32:y:2006:i:4:p:504-512) |
| Self-set deadlines help less than external ones, with mixed replications | not built; interim deadlines stay optional | [Ariely & Wertenbroch 2002](https://erationality.media.mit.edu/papers/dan/eRational/Dynamic%20preferences/deadlines.pdf), [NBER w19874](https://www.nber.org/papers/w19874.pdf) |

Not verified: the claim that a shrinking limit increases dread is the author's inference, not a finding. That is why P5 has forecasts, a rate limit on drops and a pause. The tool supports the member; it is not a treatment.

## 2. Feature list

| ID | Feature | Phase | Needs |
|---|---|---|---|
| F0 | Task fields: effort, dread, cue, first step; "last active" per member | P0 | |
| F1 | Rescue flow: soft overdue wording, one-tap re-plan, landmark times | P1 | P0 |
| F1b | Optional reviewer-controlled grace window | P1 | F1 |
| F2 | Welcome-back screen and gentle absence nudges | P2 | P0 |
| F2b | Weekly and monthly fresh-start ritual | P2 | F2 |
| F3 | First step (manual, AI-suggested) and the five-minute start | P3 | P0 |
| F4 | If-then cues in reminders | P4 | P0 |
| F4b | Avoidance signals and offers of help | P4 | F3, F4 |
| F5 | Pressure model, daily allowance, forecast, relief, hard-week pause | P5 | P0, P3 |
| F5b | Allowance API for apps (`/api/v1`), SDKs, skill | P5 | F5 |
| F5c | Points extend the allowance | P5 | F5b, **DECISION** |
| F6 | Temptation bundles: an app item free while a task session runs | P6 | F3, F5b |
| F7 | "I'm stuck" signal to the reviewer | P7 | |

## 3. Invariants (from `CLAUDE.md`; do not break)

- The ledger is append-only; retryable writes carry `idem_key`. Spends are always accepted. Apps own prices; Bounty never learns what an app sells.
- `/api/v1` is additive only. App tokens reach only `/api/v1`, user tokens only `/api/*`. Don't raise `API_VERSION` unless unavoidable.
- Migrations: add a numbered step in `migrations.py`; never edit a shipped step or `db_schema.py`.
- Every owned row has `user_id`; filter every query by it. Nobody reads another member's data (`members.target` / `can_view`).
- Every task edit goes through `edits.py` (formerly `changes.py`). The re-plan flow must use it, never `tasks.update` directly.
- The web app uses `h()` and `textContent`; never `innerHTML` with data. New modules go in `SHELL` in `sw.js` (`tests/test_static.py`), and the cache name is bumped.
- CLI parity: every new `/api/*` route has a `bounty` command with `--json` (or an entry in `NOT_CLI` with the reason). SDK parity: `sdk/openapi.yaml`, `sdk/js` and `sdk/python` change together with identical semantics, then `scripts/sync-skill-assets.sh`.
- AI features: raw `httpx` with the `transport` hook, tests mock it, every call supports `preview`, nothing is created without the member's say-so, the key is never returned or logged.
- Days off and vacations never waive a penalty. The new pause (P5) likewise never touches penalties or the ledger.

## 4. Settings (all in `user_settings`, per member)

Add to the settings API/CLI the same way `goalDaily` and `daysOff` are handled in `goals.py`.

| Key | Default | Meaning |
|---|---|---|
| `softFail` | true | P1 wording and actions on overdue notifications |
| `rescueHours` | 0 | F1b grace; 0 = off (today's behaviour). **DECISION**, see F1b |
| `comebackDays` | 2 | Days away before the welcome-back screen shows |
| `nudgeDays` | 3 | Days away before one gentle notification; 0 = off |
| `weeklyReviewDay` | `sun` | Fresh-start ritual prompt; `off` to disable |
| `allowanceMode` | off | P5 on/off. **Off by default**; nothing in P5 changes behaviour while off |
| `allowanceDefaultMin` | 120 | Minutes per day with no pressure |
| `allowanceFloorMin` | 20 | The least the allowance reaches |
| `focusMinPerDay` | 240 | Minutes of real work the member can give a day |
| `workWindow` | 08:00-22:00 | Used to prorate today's capacity |
| `maxDropPerDay` | 0.25 | Largest fall in the daily budget from one day to the next |
| `reliefRate`, `reliefCapMin` | 1.0, 30 | Minutes returned per minute worked, and the daily cap |
| `defaultEffortMin` | 30 | Effort assumed for a task with none set |
| `gateOnDebt` | true | **DECISION**; see F5b |

## 5. P0: foundation

Migration step `_pressure_foundation` (verify no clash first):

- `tasks.effort_min INTEGER` (null = unset), `tasks.dread INTEGER` (null or 1 to 5), `tasks.cue TEXT NOT NULL DEFAULT ''`, `tasks.first_step TEXT NOT NULL DEFAULT ''`.
- `users.last_active TEXT`, updated by the authenticated session dependency at most once an hour (cheap: compare in memory first).

Plumb the fields through `tasks.py` (dict shape `effort`, `dread`, `cue`, `firstStep`; create and update, validated), `changes.py` (they are never penalty-easing, so they apply at once), `activity.EDIT_FIELDS`, `exports.py` and `importer.py` (round-trip), templates, `filters.py` (`effort > 30`, `dread >= 4`, `has:cue`), `bulk.py` where field edits exist, and the CLI (`bounty add/edit --effort 45 --dread 3 --cue "..." --first-step "..."`, show them in `bounty ls --json`). Quick capture (`quick.py`, the only parser): `~45m` or `~1h` for effort and `d3` for dread, exact-word matches only, with tests proving existing lines parse unchanged.

Acceptance: round-trip through export/import keeps all four fields; old clients that ignore them still work; `test_quick.py` existing cases unchanged.

## 6. P1: rescue flow

**F1.** When a task goes overdue (`scheduler.tick`), keep the penalty exactly as today, but with `softFail` on:

- The notification reads "Slipped: <title>" with a body such as "It happens. Pick a new time, or make it smaller." plus the penalty line only if the member opted into seeing it (setting `showPenaltyInNotice`, default true so behaviour is unchanged). `extra.actions` gains `replan`. The web service worker handles `replan` by opening the task's re-plan sheet; Android (`Actions.kt`) and Mac (`Notifier.swift`) follow the same pattern but are optional follow-ups.
- The task detail pane gets a **Re-plan** sheet: quick choices that are fresh-start landmarks (this evening, tomorrow morning, this weekend, next Monday, first of next month) and the pickers, then two prompts: "What's the smallest next step?" (`first_step`, with the AI suggestion button from P3 when enabled) and "When and where will you do it?" (`cue`). The due time change goes through `changes.py`; with a reviewer it may become a change request. Say so honestly in the UI ("Sent to your reviewer") and never present it as done.
- Wording follows section 13. No red counters; "Overdue" in the chrome becomes "Slipped" only where the UI isn't a functional label read by a screen reader (check `test_a11y.py`, keep accessible names clear).

**F1b (DECISION).** A grace window `rescueHours`: for N hours after due, re-planning is not treated as easing, and the penalty is charged at due + N instead of at due. Only the reviewer sets it when one exists (the member sets it when there is none), because it weakens the penalty. Implement behind the setting, default 0, with tests covering `gated()`, the scheduler and repeat spawning (which currently happens at penalization). Report it to the user as optional.

Acceptance: with `softFail` on, an overdue notice contains no shaming wording, offers `replan`, and a re-plan with a reviewer creates a change request; existing penalty tests still pass untouched; with `softFail` off nothing changes.

## 7. P2: welcome-back and fresh start

**F2.** `GET /api/comeback` returns `{show, daysAway, slipped, suggestion, freshStart}`:

- `show` is true when `now - users.last_active >= comebackDays` and the member has open slipped tasks or any open tasks.
- `suggestion` is one task: the open task with a `first_step`, lowest dread, smallest effort, nearest due; if none, a prompt to add a first step to the most pressing task.
- `freshStart` is `{count, to}`: how many slipped tasks could move and the landmark they would move to.
- Web: on load, if `show`, a full-screen sheet before any list: "Welcome back." One suggested step with a **Start 5 minutes** button, and **Fresh start** which moves all slipped tasks to the landmark through `bulk.py`. The result must be honest per task ("12 moved, 3 waiting for your reviewer"). A "Not now" closes it and `last_active` updates.
- Scheduler: when away for `nudgeDays`, send one gentle notification ("Nothing is on fire. One small thing when you're ready: <first step>"), at most one per absence, never more than three in a row, and nothing at all for members on a day off or vacation (`goals.days_off`). Store `lastNudgedOn` in `user_settings`.

**F2b.** On `weeklyReviewDay` evening (and the first of the month) a notification opens a planning sheet: choose up to three tasks for the coming week, set a `cue` for each, move slipped tasks. `GET /api/week/plan` and `POST /api/week/plan` (`{taskIds, cues, moveSlippedTo}`), applied through the normal task paths. CLI: `bounty week`.

Acceptance: after 3 days of no activity the first screen shows no task list; fresh start is idempotent; a day off suppresses nudges; the sheet is keyboard and screen-reader usable.

## 8. P3: first step and the five-minute start

**F3.**

- `first_step` is editable in the detail pane and quick add (`>` prefix is a suggestion; the agent chooses a free token).
- `ai.py`: `first_step(store, user, task_id, preview=False)` asks Claude for **one physical action under five minutes** (a verb and an object, at most 100 characters) given the title, notes and sub-tasks. The answer is shown and the member accepts or edits it; nothing is saved by the call. Reuses `may_use`, the `transport` hook and `preview`. Tests mock the transport.
- Work sessions: migration step `_work_sessions` adds `work_sessions(id, user_id, task_id, started, planned_min, ended, minutes, outcome)` where `outcome` is `done`, `stopped` or `expired`. Routes: `POST /api/tasks/{id}/start {minutes}` (5, 15 or 25; one running session per member), `POST /api/work/{id}/stop`, `GET /api/work/current`. A session with 1 minute or more counts as real work; stopping early is a normal outcome with no consequence. `activity.record` adds `started` and `stopped` kinds. Update the module docstring of `activity.py`.
- UI: a **Start** button on the task row, the detail pane and the welcome-back sheet; a timer that survives reload (the server holds the truth) and ends with "Done. Keep going, or stop?".
- CLI: `bounty start <task> [--minutes N]`, `bounty stop`, `bounty work --json`.
- Worked minutes feed `effort` progress (section 10) and relief.

Acceptance: stopping at 30 seconds is allowed and cheap; a second `start` while one runs returns the current session; sessions never touch the ledger.

## 9. P4: cues and avoidance help

**F4.** A task's `cue` appears in every reminder body ("When: after lunch at the desk, then open the thesis") and on the detail pane. When a task has `dread >= 3`, `effort >= 60` or priority 1, creating or re-planning it asks for a cue (skippable). If the member's platform supports place reminders (Android), offer to attach one with the cue as its text. Optional second prompt "If dread hits, I will...": store as part of `cue` (one text), not a new field.

**F4b.** Avoidance signals, read from existing data plus two new activity kinds (`snoozed`, `postponed`; add one `activity.record` line at the snooze and due-moved-later choke points, and verify whether `updated` already records old and new due):

- A task is **avoided** when it is open and any of: 3 or more snoozes plus postponements in 14 days; `dread >= 4` and untouched (no session, no edit) for 7 days; slipped twice in a row for the same repeat series.
- `GET /api/avoidance` returns `[{task, signals, offers}]` with offers drawn from `shrink` (suggest a first step), `split` (existing Assist proposals), `start` (5 minutes), `askForHelp` (P7).
- Web: at most one gentle card on Today ("This one keeps slipping. Want a hand?"), never a list, never red. CLI: `bounty avoidance`.

Acceptance: signals are computed with SQL only (see `scripts/bench.py`; add a timing for ~20k tasks); one card at most; dismissing it hides it for 7 days.

## 10. P5: pressure and allowance

This is the largest phase. Do it in four steps and stop for review after the simulator.

### 10.1 Pure core: `pressure.py`

A pure function with no I/O so it can be simulated and property-tested:

```
compute(items, settings, now, calendar) -> {
  load: 0..1, allowanceMin, floorMin, defaultMin,
  binding: {deadline, demandMin, capacityMin, items:[...]},   # why
  forecast: [{inDays, allowanceMin}]                          # no progress assumed
}
```

**Work items.** From the member's open tasks, one item per leaf task plus one per parent that has its own explicit `effort_min`:

- `remaining = max(0, (effort_min ?? durationMin ?? defaultEffortMin) - workedMin)`, where `workedMin` is the sum of that task's work-session minutes. A parent's own item counts only an explicit effort. Sub-tasks carry their own effort.
- `due` is the task's own, else the nearest ancestor's. An item with no due is "undated".
- `priority` is the best (lowest number) of the task and its ancestors. Weights: P1 1.5, P2 1.2, P3 1.0, P4 0.8 (constants in one dict, tunable).
- **Dread and points do not enter the model** (principle 4; points are a reward currency, not urgency).

**Capacity.** `capacity(day)` is `focusMinPerDay`, or 0 on a day off, vacation or pause (`goals.days_off`, vacations), with today prorated by the hours left in `workWindow`. `C(d)` is the sum of capacity from now to deadline `d` (a floor of 30 minutes so a deadline an hour away doesn't divide by nearly zero).

**Load (earliest-deadline cumulative demand).** For each distinct effective deadline `d` within `horizonDays` (default 60), `D(d)` is the weighted remaining effort of all items due on or before `d`, and `load_d = D(d) / C(d)`. Overdue items count with `C = 30`. Then:

```
load = clamp(max_d load_d + undatedRamp, 0, 1)
undatedRamp = min(0.15, 0.15 * mean(age_days / 60) over undated items)   # old undated tasks still matter a little
allowance = floor + (default - floor) * (1 - load) ** curve              # curve defaults to 1.0
```

The deadline `d` that attains the max is the **binding constraint**; the items due by `d`, largest first, are the reasons shown to the member. This is what makes every task count (all of them enter `D(d)`) while the display stays explainable.

**Forecast.** Re-run `compute` for `now + 1, 3, 7, 14 days` with no progress; report the allowance for each.

### 10.2 Simulator (first deliverable, review gate)

`scripts/pressure_sim.py`: replays a member's real tasks day by day (created, due, done, effort, sessions where present) through `compute` and prints a table and an SVG of the daily allowance, plus the largest one-day drops. Takes `--member`, `--from`, `--to`, and constants as flags. **Stop here and show the user** the curve on their own history before wiring anything else, then tune constants together.

Property tests (`tests/test_pressure.py`), using hypothesis if it is already a dependency, otherwise seeded random cases:

- Allowance is always within `[floor, default]` and deterministic.
- Completing an item never lowers the allowance; adding an item never raises it.
- More capacity never lowers it. Dread and points have no effect.
- Moving a due date later never lowers it (but remember `changes.py` gates easing penalties).
- Parent and sub-task effort is never counted twice.

### 10.3 Daily budget, relief, pause

Migration step `_allowance` adds:

- `allowance_days(user_id, day, budget_min, load, bonus_min, snapshot, computed_at)` with the local day from `goals.day_sql` conventions, and `pauses(user_id, first, last, note, created)`.
- **Budget rule.** The first read of a local day computes the budget. Within the day it can only **rise** (a completion or a session lowers the load; it recomputes and keeps the maximum), never fall. Across days it falls by at most `maxDropPerDay` of the previous day's budget and never below the floor. This is principle 3: no intraday punishment, no cliff.
- **Relief.** A finished work session adds `min(minutes * reliefRate, reliefCapMin - already)` to `bonus_min`. Acting pays at once.
- **Pause ("hard week").** `POST /api/pause {days <= 14, note}`: capacity-based load becomes 0 for those days (budget = default), limited to 14 days in any 30. The reviewer is notified. It never touches penalties or the ledger. `DELETE /api/pause` ends it. CLI: `bounty pause`.
- **Heads-up.** When the forecast shows a fall of 30% or more within 7 days, send one notification ("Things get tighter from Thursday: the thesis. Here's what gives time back: ..."), once per binding deadline.

### 10.4 Routes (member side, `/api/*`) and UI

- `GET /api/allowance` returns `{day, budgetMin, bonusMin, usedMin, remainingMin, floorMin, defaultMin, load, binding: [{taskId, title, minutes}], forecast, pausedUntil, nextChangeAt}`. Reads accept `member` for a reviewer.
- `PUT /api/allowance/settings` for the keys in section 4. `GET /api/allowance/usage` lists reported usage.
- `/api/summary` gains `allowance: {remainingMin, load}` (additive) for the chrome.
- Web `views/allowance.js`: a ring or bar for today (used, remaining, bonus), a plain sentence ("Tightening Thursday because the thesis needs about 14 h before Friday"), a "What gives time back" list (each item with a Start button), the forecast, the pause button, and the table view for screen readers. Charts are plain SVG with a table, as in Insights.
- CLI: `bounty allowance [--json]`, `bounty allowance explain`.

### 10.5 F5b: the app-facing API (`/api/v1`, additive)

- `GET /api/v1/allowance` returns `{day, budgetMin, usedMin, remainingMin, band, message, validUntil, gate}`. `band` is one of `open`, `tight`, `floor`; `message` is a short generic string ("Tightening: 2 deadlines this week"). **Never include task titles** (apps don't learn what the member is doing; it is the member's data). `gate` is `{allow: bool, reason}` computed on the server so apps don't reimplement the rule. `validUntil` lets apps cache the answer and keep working offline, reconciling later like offline spends.
- `POST /api/v1/usage` takes `{item, seconds, at, idem_key, session?}`, always accepted (offline usage has already happened), idempotent on `idem_key`. A `session` that matches an active bundle (F6) doesn't count toward the budget.
- `gate.allow` is `remainingMin > 0` when `allowanceMode` is on. **DECISION `gateOnDebt`:** today a balance of 0 or below locks every app. Recommended: with the allowance on, debt no longer locks apps (it is a shame trigger and the allowance now plays that role); default `true` keeps today's behaviour until the user decides.
- Update `sdk/openapi.yaml`, `sdk/js`, `sdk/python` with identical semantics (`allowance()`, `reportUsage()`), their tests, `tests/test_sdk_parity.py`, then `scripts/sync-skill-assets.sh`. Update `skills/bounty-integrate`: `SKILL.md` and `references/api.md` describe the gate as "allowance first" (check `gate.allow`, report usage, cache by `validUntil`), keeping points as an optional price layer.
- Document in `README.md` and `GLOSSARY.md` (Allowance, Pressure, Slipped, Hard week, First step, Cue, Work session).

### 10.6 F5c: points extend the allowance (DECISION; build last, off by default)

The recommended role for points: they buy minutes **beyond** the allowance, at a price that rises with pressure. Bounty must not set app prices, so it only exposes `priceFactor = 1 + k * load` (k = 1 by default) in `GET /api/v1/allowance`; an app may multiply its own price by it, and uses the existing `spend` to charge. Nothing else changes. Build only after the user confirms points should work this way (alternative: points become pure score).

### 10.7 Calibration (not in this spec's scope; leave a hook)

Log each allowance computation (`snapshot` above) so a later phase can learn per-label estimate bias (actual worked minutes over estimated effort, shrunk toward 1 with a prior until 20 samples). Do not build the learner now.

## 11. P6: temptation bundles

**F6.** A member can attach a bundle to a task: "while a session on this task runs, <app item> is free." Table `bundles(id, user_id, task_id, app_id, item, created)` (migration step in the `_allowance` family or its own). `item` is an opaque string the app understands, as with `spend`; Bounty learns no prices. While a work session for the task is active, `GET /api/v1/allowance` includes `bundles: [{item, session, until}]`, and usage reported with that `session` doesn't count toward the budget. Routes `/api/tasks/{id}/bundles` (CRUD), CLI `bounty bundle`. SDK and skill updated as in 10.5. The Narrate side (`../narrate`) is out of scope; document how it would adopt it in the skill reference.

Acceptance: free usage never goes through the ledger; ending the session ends the free window; an app that ignores `bundles` still works.

## 12. P7: "I'm stuck"

**F7.** `POST /api/tasks/{id}/stuck {note?}` (the task's member only) sends the reviewer a notification and a "Needs you" item (`views/needs.js`): "<member> is stuck on <task>. Not late, just stuck." The reviewer replies through the existing comments thread; the member sees it on the task. No penalty, no change to the task, `activity.record('stuck')`. Without a reviewer the button isn't shown. CLI `bounty stuck <task>`. A reviewer sees a member's avoidance cards read-only.

Acceptance: only the member's reviewer is notified; access follows the task (`members.can_view`).

## 13. Copy guide

| Avoid | Use |
|---|---|
| failed, missed, lazy, behind | slipped, still open, not yet |
| Overdue (in headings and notices) | Slipped (keep "overdue" for screen-reader labels where it is the clear term) |
| You lost 10 minutes | Today's time is 110 min. Starting a 5-minute step gives back 5. |
| streak lost | streak paused / starts again today |
| Do it now | Smallest next step: <first step> |

Notices are short, say what happened to the task and not to the person, and always end with one action.

## 14. Tests and definition of done (every phase)

- New tests for each route, scheduler change and pure function; mocked transport for AI; `test_a11y.py` and `test_static.py` stay green; `scripts/bench.py` timings for any new aggregate over ~20k tasks.
- All four checks pass (`server` pytest, `sdk/python` pytest, `sdk/js` npm test, `sync-skill-assets.sh --check`), plus `swift test` if `macos/` changed.
- `CLAUDE.md` layout lines, `README.md` and `GLOSSARY.md` updated for what you added. One commit per phase on a branch from `todoist-parity`. Don't push or merge.
- Final report to the user: what shipped, the DECISION items and the default you used for each, anything that differed from this spec and why, and what you couldn't verify (Android, Mac, real screen readers, the NAS).

## 15. Out of scope

Training a neural network or any learned policy; per-app limits (the shared daily pool is the default, per-app caps can be a later setting); a points goal; changes to the ledger kinds; clinical features or any claim of treatment; screen-time enforcement inside other apps (apps gate themselves); interim self-set deadlines (the evidence is mixed).

## 16. Open decisions for the user

1. **Points role (F5c).** Recommended: points buy extra minutes beyond the allowance at a pressure-scaled price. Alternative: points become only a score. Default: not built until confirmed.
2. **Debt and the app gate (`gateOnDebt`).** Recommended: the allowance gates, debt does not. Default: unchanged.
3. **Rescue grace (`rescueHours`).** Whether re-planning within N hours after due avoids the penalty. Default: 0.
4. **Shared pool versus per-app limits.** Default: one shared daily pool.
5. **Wording.** "Slipped" versus "Overdue" in the chrome.
