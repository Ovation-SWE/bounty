# Glossary

**Member**
: A person with an account. Each member has their own tasks, inbox, offers, invite links, paired apps and **wallet**. Older docs call the one member of a single-person Bounty the **owner**.

**Admin**
: The first account. The admin adds and removes members and changes server-wide settings (publicUrl, ntfy server and token). Otherwise an ordinary member.

**Reviewer** (formerly the accountability partner)
: Another member who reviews what a member checks off. Each member has at most one; one person may review several members. Only the reviewer approves, rejects, decides change requests or adjusts the member's points while one exists, and only they can attach a penalty to an offer for that member. A reviewer can see the data of the members they review (`member` on reads), nothing else. API: `/api/reviewer`, `hasPartner` in `/api/me` means "has a reviewer".

**Task**
: Something to do, with a **bounty**: the points it pays.
: Status runs `open` → `done` (paid, awaiting review) → `approved` or `rejected`. `archived` hides a task that has ledger history.

**Project**
: A member's own list of tasks, maybe inside another project (up to 4 levels), with a color and a favorite flag. A task has one project or none ("No project" in the web app; not to be confused with the **Inbox**). Archived once nothing in it is open. API: `/api/projects`, task `projectId` (and its name in `project`).

**Section**
: An ordered group inside one project. API: `/api/sections`, task `sectionId`.

**Label** (formerly tag)
: A member's own name for a kind of task; any number per task. API: `/api/labels`, task `labels` (and the same names in `tags`), the `tag` filter.

**Sub-task**
: A task under another (`parentId`), up to 4 levels. It sits in its parent's project and section and moves with it, and pays its own points: finishing the parent leaves it open.

**Priority**
: 1 (P1, highest) to 4 (P4, none, the default).

**Filter** (query)
: A line in the filter language (`filters.py`) that picks a member's tasks, e.g. `@Work & (p1 | overdue)`. A comma splits it into **groups**, each its own list. Open tasks only, unless it names a `status:`. API: `GET /api/filter?query=`.

**Saved filter**
: A filter with a name, colour, favourite flag, order and layout. Each member's own. API: `/api/filters`, CLI: `bounty filter`.

**Search**
: Full-text search over a member's task titles, notes and comments (the FTS5 index `task_fts`). API: `GET /api/search`, filter term `search:`.

**Layout**
: How a project or saved filter is shown: `list`, `board` or `calendar`. Stored on the project / filter.

**Bulk action**
: One action (complete, reschedule, move, priority, label, delete) on many tasks, each through its normal path, with a result per task. API: `POST /api/tasks/bulk`, CLI: `bounty bulk`.

**Due / planned**
: `due` is the deadline: passing it can charge the penalty. `scheduledAt` (planned) and `durationMin` say when the member means to do it; they cost nothing. The calendar feed shows the planned time when there is one.

**Comment**
: A note on a task, written by its member or their reviewer: a thread between the two. It belongs to the task's member (`user_id`); only its author edits or deletes it. API: `/api/tasks/{id}/comments`, `/api/comments/{id}`.

**Attachment**
: A file on a task (or on one of its comments). Stored once per content in the files folder (`<data>/files`, or `BOUNTY_FILES_DIR`), never under the name it was uploaded with, and served only as a download to someone who can see the task. The upload limit is the server setting `attachmentMaxMB` (default 100). Not in the database backups. API: `/api/tasks/{id}/attachments`, `/api/attachments/{id}`.

**Activity**
: The append-only log of what happened to a member's tasks and who did it: created, updated (which fields), completed, reopened, approved, rejected, deleted, change requested, commented, attached. Kept after a task is deleted. API: `/api/activity`, `/api/tasks/{id}/activity`.

**Inbox**
: Lines a member captured without points. An item is `open`, then `filed` (a normal task now exists) or `discarded`. It is not a task: it never penalizes or touches the ledger. API: `/api/capture`.

**One-line capture**
: Typing a task as one line (`quick.py`). Points make it a task at once; otherwise it waits in the inbox.

**Streak**
: For a repeating task, the run of on-time occurrences ending at the newest settled one. Each settled occurrence is a `hit` (on time), `late` (done after its penalty was charged), `miss` (charged, never done) or `rejected`; late, miss and rejected end the streak. "9 of the last 10" counts hits among the newest ten. Worked out from the tasks (`series`), not stored. API: `/api/streaks`.

**Goal**
: A number of tasks to complete per day (`daily`) or per week (`weekly`, Monday to Sunday), in the member's own timezone; 0 turns it off. Done and approved tasks count. No points goal: a member sets their own points. API: `/api/goals`.

**Goal streak**
: The run of days (or weeks) that met the goal, ending today. Today can't break it while it lasts; a day off neither breaks nor extends it. Worked out from the tasks with the current settings, not stored.

**Day off**
: A weekday the member doesn't work toward goals (`daysOff`, e.g. sat, sun), or a day in a vacation. Pauses goal streaks and habit streaks (a miss on a day off is left out of a habit's streak). Never waives a penalty or touches the ledger.

**Vacation**
: A range of days off (`vacations`: first and last day, or open-ended until ended). "Vacation mode" starts one today. API: `/api/goals/vacations`.

**Insights**
: What a member got done, read from their tasks, ledger and activity: completions per day and week, points earned and spent, on time vs late vs missed, and per project. A reviewer can read a member's. API: `/api/insights`, `/api/insights/projects/{id}`.

**Change request**
: With a reviewer, a member's edit that eases a penalty on their own task (lower penalty, later or cleared due time, changed or removed repeat, delete) waits as a request: `pending` → `approved`, `denied`, `cancelled`, or `expired` (the penalty was charged first). The rest of the edit applies at once. The first 10 minutes of a task you made yourself are exempt. The member's reviewer decides; the member can cancel.

**Offer**
: A task someone proposes to a member (assigning it). Status runs `pending` → `accepted` (a normal open task now exists on their list), `declined` or `withdrawn`.
: Any member can offer another member a task from their account (`to`); only the recipient's reviewer can attach a penalty. Anyone without an account uses an **invite link** and can't.
: The recipient may change the points or due time when accepting.

**Invite link**
: A `bty_inv_…` token in a URL (`/offer.html#…`) that lets someone without an account send offers to the member who made it. It reaches nothing else, and that member can revoke it.

**Reminder**
: A nudge about one task; a task can have several. `absolute`: at a time, optionally again every `repeatMin` minutes while the task is open. `relative`: `offsetMin` minutes before the task's `due` (its `anchor`; `scheduled` once tasks have a scheduled time). `location`: on arriving at or leaving (`trigger`) a place (`lat`, `lng`, `radiusM`); only the Android app fires these. Time reminders keep `nextFireAt`, which the scheduler fires once; **snooze** sets it later. A reminder belongs to its task's member; their reviewer can read it. API: `/api/tasks/{id}/reminders`, `/api/reminders`.

**Default reminder**
: The member's `reminderMinutes` setting (60 by default): a "Due soon" notification for tasks without time reminders of their own.

**Penalty**
: The points charged once when an open task passes its due time. It defaults to half the task's points.

**Repeat rule**
: `daily`, `every:N`, `weekly:MO,WE` or `monthly:D`. When an occurrence is done or missed, the next one is created.

**Ledger / entry**
: The append-only record of point movements. Kinds:
: - `earn`: a task checked off
: - `revoke`: undone or rejected
: - `penalty`
: - `spend`: by an app
: - `adjust`: a reviewer's bonus or fine (or the member's own, without a reviewer)

**Balance**
: The sum of a member's own ledger entries. It can be negative (**debt**).

**canSpend**
: balance > 0. When it's false, every paired app must stop paid usage. This is the **hard gate**. With the **allowance** on, the wallet's `canSpend` follows the allowance **gate** instead, so apps that only read the wallet obey it too.

**Pending**
: Points paid for a member's tasks still awaiting their reviewer's review. They are already included in the balance, and a rejection takes them back.

**App**
: A program paired with Bounty that spends points. It owns its prices and items. Bounty only records `{points, item}`.

**Pairing**
: The app shows a 6-digit **code**, and a member approves it; the app then spends that member's points only. The app then claims its **app token** (`bty_app_…`) once.

**Spend**
: `{points, item, idem_key, at, device}`. The **idem_key** makes retries and offline replays count once.

**Meter**
: The SDK helper that turns time in use into spends at the app's rate, and calls `onExhausted` at zero.

**Proxy mode**
: An app with its own server keeps the token there, and its clients spend through it (`prefix`, `auth: false`).

**Template**
: A named set of task fields to create again. Due times are kept as offsets from when it was saved, and applied relative to now.

**Calendar feed**
: An ICS URL with a `bty_cal_…` token that lists open tasks with a due time. Its privacy is `busy`, `title` or `full`. It is served only by the separate calendar listener, and the token reaches nothing else.

**Import key**
: A key derived from an imported row's content, kept in `import_keys`, so re-importing the same file adds nothing twice.

## Pressure and recovery

**Overdue**
: An open task past its due time. The app's word for it everywhere (headings, notices, badges). Notices about it are calm (`softFail`): what happened to the task, never to the person, and one action (Re-plan).

**Rescue window**
: `rescueHours` (default 2) after a task's due time. Re-planning it in that window (a new time, smaller, or a cue) avoids the penalty, and a later due time in the window doesn't wait for the reviewer. One soft notice is sent when the task goes overdue. A member with a reviewer can't change it; the reviewer can.

**Re-plan**
: Give an overdue (or any) task a fresh start: a landmark (this evening, tomorrow morning, the weekend, Monday, the 1st) or an exact time, the smallest next step, and a cue. Through `changes.py`, like any edit. API: `/api/tasks/{id}/replan`, CLI: `bounty replan`.

**Effort**
: Minutes a task needs (`effort`, e.g. `~45m` in one-line capture). Feeds **pressure**; without it, `durationMin`, else `defaultEffortMin` (30).

**Dread**
: How much a member dreads a task, 1 to 5 (`d4` in one-line capture). Earns help (the avoidance card), never weight in pressure.

**First step**
: The smallest next step of a task (`firstStep`, `> open the doc` in one-line capture). Shown on the row and in notices. AI can suggest one (`/api/ai/first-step`).

**Cue**
: When and where the member will do a task ("Tuesday after lunch, at my desk"). Shown in its reminders.

**Work session**
: A short timed start on a task (5, 15 or 25 minutes); stopping early is fine. Finished minutes add to the task's `workedMin` (lowering its remaining effort) and, with the allowance on, give time back today. Never touches the ledger. API: `/api/tasks/{id}/start`, `/api/work/*`.

**Welcome back**
: After `comebackDays` away (no writes), the app opens with a calm summary and two choices: start five minutes on one thing, or a **fresh start** that moves every overdue task to tomorrow morning. `last_active` moves on writes only. API: `/api/comeback`.

**Week plan**
: Up to three tasks picked for the week, each with a cue, on `weeklyReviewDay` (and the 1st of the month). API: `/api/week/plan`.

**Avoidance card**
: Offered on Today for a task that keeps slipping (snoozed or postponed 3 times in 14 days, dreaded and untouched for a week, or a repeat whose last two rounds were penalized): shrink it, split it, start five minutes, or ask the reviewer for help. Hidden for 7 days on request. API: `/api/avoidance`.

**I'm stuck**
: A member tells their reviewer they're stuck on a task: a notification and an item in Needs you, no penalty, nothing changes. The reviewer answers in the task's comments. API: `/api/tasks/{id}/stuck`, `/api/stuck`.

**Pressure (load)**
: How tight a member's deadlines are, 0 to 1 (`pressure.py`). For each deadline in the next `horizonDays`, the weighted remaining effort of everything due by then over the focus time until then (`focusMinPerDay` within `workWindow`, none on days off, vacations or pauses); the largest is the load, and that deadline is the **binding** one, its tasks the reasons. Overdue work counts against 30 minutes. Old undated tasks add a little (up to 0.15). Priority weights it (P1 1.5 to P4 0.8); dread and points don't.

**Allowance**
: Minutes a day of app time, one pool shared by all a member's apps (`allowanceMode`, off by default): `floor + (default - floor) * (1 - load) ^ curve`. Within a day it only rises; from one day to the next it falls by at most `maxDropPerDay`. Work sessions give minutes back (`reliefCapMin` a day). API: `/api/allowance`, `/api/v1/allowance`; CLI: `bounty allowance`.

**Band**
: How the allowance reads to an app: `open`, `tight` (below three quarters of the way from the floor to the default) or `floor`.

**Gate**
: `{allow, reason, paid}` in `/api/v1/allowance`, worked out on the server. With the allowance on: allowed while minutes remain (`allowance`); after that, while the balance is above 0, points buy more (`points`, `paid`) if `pointsExtend`; otherwise `allowanceUsed`. Debt locks apps only with `gateOnDebt`. With the allowance off: the wallet rule.

**priceFactor**
: `1 + priceK * load`, in `/api/v1/allowance` when points may buy time past the allowance. An app multiplies its own price by it; Bounty still never learns prices.

**Usage**
: Time an app reports (`POST /api/v1/usage {seconds, item, idem_key, at, session?}`). Always accepted, counted once per `idem_key`, on the member's local day of `at`. Never touches the ledger.

**Hard week (pause)**
: Up to 14 days in any 30 when the allowance is full and no capacity is counted. The reviewer is told. Penalties and the ledger are unchanged. API: `/api/pause`, CLI: `bounty pause`.

**Heads-up**
: One notification when the forecast allowance falls 30% or more within a week, once per binding deadline.

**Temptation bundle**
: An app's item (`item`, the app's own name for it, or anything in the app) tied to a task: free while a work session on that task runs. Apps see it in `/api/v1/allowance` `bundles` with a `session`; usage reported with that session doesn't count toward the allowance. Never the ledger. API: `/api/tasks/{id}/bundles`, CLI: `bounty bundle`.

