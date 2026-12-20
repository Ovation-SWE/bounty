# Glossary

**Member**
: A person with an account. Each member has their own tasks, inbox, offers, invite links, paired apps and **wallet**. Older docs call the one member of a single-person Bounty the **owner**.

**Admin**
: The first account, or whoever it was handed to (`/api/admin/hand-over`). There is always exactly one. The admin adds, closes, reopens and deletes members, makes password reset links, and changes server-wide settings (publicUrl, ntfy server and token, sign-up, member list, the AI key and daily limit). Otherwise an ordinary member.

**Closed account**
: A member's account that was closed (by the admin, or by themselves). Its data and ledger stay; it can't sign in, its paired apps stop working, the scheduler charges nothing and sends nothing, and its partners and shared projects let go of it. Only the admin sees it in the member list, and can reopen it; what fell due meanwhile isn't charged. `users.disabled`; API: `/api/members/{id}/close`, `/reopen`, `/api/account/close`.

**Reset link**
: A single-use link (`/#reset=bty_reset_...`, 24 hours) that lets a member set a new password. The admin makes it (`/api/password/reset-links`), or `bounty recover` on the server itself. Using it ends every sign-in of that member. The token reaches only `/api/password/reset`.

**Sign-in** (session)
: A `bty_usr_` token from logging in, kept as a cookie or by the CLI. Each member lists theirs and ends any (`/api/sessions`). One unused for 90 days ends; changing your password ends all but the current one. A browser or app can hold several members' sign-ins and switch between them (`/api/device/*`).

**Block**
: One member shutting another out: their partnership, contacts, shared projects and pending offers end, neither can make new ones or see the other focusing, and the blocked member no longer sees them listed. The blocked member isn't told. API: `/api/blocks`.

**Sign-up**
: A person creating their own member account from the login screen (`/api/signup`). The admin's `signup` setting says who may: `open` (anyone who reaches the server, the default), `invite` (only with a join link) or `closed`.

**Join link**
: A single-use link (`/#join=bty_join_...`) that lets one person sign up within 7 days. Any member can make one unless sign-up is closed. Not the same as an invite link, which lets someone offer you tasks without an account. API: `/api/join-links`.

**Accountability partner** (replaced the reviewer)
: Another member a member picks to hear about their **failures**. Each member has at most one; one person may be the partner of several members. Naming someone sends a request: they become the partner only when they accept, and can step down later (`/api/partner/requests/{member}/accept`, `/decline`, `/api/partner/of/{member}`). A partner has no powers: they can't approve, reject, edit, delete or adjust anything, and they see none of the member's data except the failure feed. They can always offer the member tasks. API: `/api/partner`, `partner` and `partnerOf` in `/api/me`; CLI: `bounty partner`.

**Failure**
: A task a member missed: the scheduler charged its penalty (after the **rescue window**), or the member deleted it while open and past due. Recorded once per task in an append-only table, with a snapshot of its title, due, penalty, who gave it and whether it was **private**. The partner gets a notification and sees it in their feed, misses on tasks the partner gave first. API: `/api/failures` (your own), `/api/partner/failures` (as a partner); CLI: `bounty failures`, `bounty partner failures`.

**Private**
: A task labelled `private` (any case). If it's missed, the failure is recorded but the partner never hears. Decided at the moment of the miss: labelling it later doesn't hide an earlier failure.

**Contact**
: A member you added because you want them to be able to offer you tasks. One-way: adding Sam lets Sam offer to you, not you to Sam. Your partner can always offer. API: `/api/contacts`; CLI: `bounty contacts`.

**Task**
: Something to do, with a **bounty**: the points it pays.
: Status runs `open` → `approved` (paid, when checked off; the member can undo it). `done` and `rejected` remain only on rows from before partners replaced reviewers. `archived` hides a task that has ledger history.

**Project**
: A member's own list of tasks, maybe inside another project (up to 4 levels), with a color and a favorite flag. A task has one project or none ("No project" in the web app; not to be confused with the **Inbox**). Archived once nothing in it is open. API: `/api/projects`, task `projectId` (and its name in `project`).

**Shared project**
: A project its owner shares with other members. Each of them puts their own tasks in it and sees everyone's tasks in it (title, who, due, points; never ones labelled private), but each task stays its member's, paying into their wallet, and nobody edits anyone else's. Only the owner renames, archives, deletes or shares it. Members of a shared project may offer each other tasks in it without being contacts; an unassigned task is a **board post** in it. Leaving takes your tasks out of it (you keep them). Sub-projects aren't shared with it. API: `/api/projects/{id}/shared`, `/api/projects/{id}/members`; CLI: `bounty share`.

**Board post** (the bounty board)
: A task put up for grabs: `open` → `claimed` (it's now a task on the claimer's list, given by the poster) or `withdrawn`. The first to claim it gets it, and may change the points, penalty or due time, as with an offer. A post can also take several claims (`slots`, 0 for no limit) and let one member claim it again once they finished the last one (`perPerson`); it's `claimed` once every slot is taken. Visible to the members who let the poster offer them tasks, or, in a shared project, to its members. API: `/api/board`; CLI: `bounty board`.

**Receipt**
: The note a task's giver (an accepted offer, a claimed post) gets when it's finished: "Sam finished: Walk the dog". Good news only; misses go to the member's partner and nobody else. Not for tasks labelled private.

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
: A note on a task, written by its member (older ones may be from a former reviewer). It belongs to the task's member (`user_id`); only its author edits or deletes it. API: `/api/tasks/{id}/comments`, `/api/comments/{id}`.

**Attachment**
: A file on a task (or on one of its comments). Stored once per content in the files folder (`<data>/files`, or `BOUNTY_FILES_DIR`), never under the name it was uploaded with, and served only as a download to someone who can see the task. The upload limit is the server setting `attachmentMaxMB` (default 100). Not in the database backups. API: `/api/tasks/{id}/attachments`, `/api/attachments/{id}`.

**Activity**
: The append-only log of what happened to a member's tasks and who did it: created, updated (which fields), completed, reopened, deleted, commented, attached (approved, rejected and change requested on older rows). Kept after a task is deleted. API: `/api/activity`, `/api/tasks/{id}/activity`.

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
: What a member got done, read from their tasks, ledger and activity: completions per day and week, points earned and spent, on time vs late vs missed, and per project. API: `/api/insights`, `/api/insights/projects/{id}`.

**Change request** (retired)
: Edits that eased a penalty used to wait for the reviewer. Now every edit applies at once; old requests were cancelled and stay in the `changes` table.

**Guide**
: The in-app walk-through of Bounty (`guide.md`): parts, each ticked off by hand or by itself (a **check**: Bounty saw the member do it), and a dated **What's new** list. Progress is each member's own. API: `/api/guide`; CLI: `bounty guide`.

**Give**
: Offering one of your own open tasks to a member, or to anyone (a board post), from quick add (For, or `+Sam` / `+anyone` in the line), the drag dock's "Give to" row, the task pane or Assist. The task stays yours until they accept or claim it; then it leaves your list. Finishing or deleting it first takes the offer back. API: `POST /api/tasks/{id}/give`; CLI: `bounty give`.

**Offer**
: A task someone proposes to a member (assigning it). Status runs `pending` → `accepted` (a normal open task now exists on their list), `declined` or `withdrawn`.
: A member can offer you a task from their account (`to`) only if you added them as a **contact**, or they're your partner. They may suggest a penalty. Anyone without an account uses an **invite link**, and can't suggest one.
: The recipient may change the points, penalty or due time when accepting.

**Invite link**
: A `bty_inv_…` token in a URL (`/offer.html#…`) that lets someone without an account send offers to the member who made it. It reaches nothing else, and that member can revoke it.

**Reminder**
: A nudge about one task; a task can have several. `absolute`: at a time, optionally again every `repeatMin` minutes while the task is open. `relative`: `offsetMin` minutes before the task's `due` (its `anchor`; `scheduled` once tasks have a scheduled time). `location`: on arriving at or leaving (`trigger`) a place (`lat`, `lng`, `radiusM`); only the Android app fires these. Time reminders keep `nextFireAt`, which the scheduler fires once; **snooze** sets it later. A reminder belongs to its task's member. API: `/api/tasks/{id}/reminders`, `/api/reminders`.

**Default reminder**
: The member's `reminderMinutes` setting (60 by default): a "Due soon" notification for tasks without time reminders of their own.

**Penalty**
: The points charged once when an open task passes its due time. It defaults to half the task's points.

**Repeat rule**
: `daily`, `every:N`, `weekly:MO,WE` or `monthly:D`. When an occurrence is done or missed, the next one is created.

**Ledger / entry**
: The append-only record of point movements. Kinds:
: - `earn`: a task checked off
: - `revoke`: undone (or, on older rows, rejected)
: - `penalty`
: - `spend`: by an app
: - `adjust`: the member's own correction

**Balance**
: The sum of a member's own ledger entries. It can be negative (**debt**).

**canSpend**
: balance > 0. When it's false, every paired app must stop paid usage. This is the **hard gate**. With the **allowance** on, the wallet's `canSpend` follows the allowance **gate** instead, so apps that only read the wallet obey it too.

**Pending**
: Always 0 now that there's no review step. Kept in the wallet so older apps still read it.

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
: A named set of task fields to create again. Due times are kept as offsets from when it was saved, and applied relative to now. **Sharing** one gives another member their own copy, "<name> (from <you>)": someone who added you, or who shares a project with you. API: `/api/templates/{ref}/share`.

**Calendar feed**
: An ICS URL with a `bty_cal_…` token that lists open tasks with a due time. Its privacy is `busy`, `title` or `full`. It is served only by the separate calendar listener, and the token reaches nothing else.

**Import key**
: A key derived from an imported row's content, kept in `import_keys`, so re-importing the same file adds nothing twice.

## Pressure and recovery

**Overdue**
: An open task past its due time. The app's word for it everywhere (headings, notices, badges). Notices about it are calm (`softFail`): what happened to the task, never to the person, and one action (Re-plan).

**Rescue window**
: `rescueHours` (default 2) after a task's due time. Re-planning it in that window (a new time, smaller, or a cue) avoids the penalty, One soft notice is sent when the task goes overdue. Past it, the penalty is charged and the miss is a **failure**.

**Re-plan**
: Give an overdue (or any) task a fresh start: a landmark (this evening, tomorrow morning, the weekend, Monday, the 1st) or an exact time, the smallest next step, and a cue. Through `edits.py`, like any edit. API: `/api/tasks/{id}/replan`, CLI: `bounty replan`.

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

**Focus together**
: A work session started with `together`: the people a member is **connected** to (a contact either way, a partner either way, or a shared project) see that they're focusing and for how long, never on what, and can join with a session on one of their own tasks, ending at the same time. `invite` notifies some of them. API: `/api/focus`, `/api/focus/{group}/join`; CLI: `bounty start --together`, `bounty focus`.

**Postponed**
: An open task whose due time was moved later twice or more in 14 days. The member's partner sees these next to their failures (never private ones), and gets one note when a task is postponed the third time. API: `/api/postponed` (your own), in `/api/partner/failures`; CLI: `bounty postponed`.

**Welcome back**
: After `comebackDays` away (no writes), the app opens with a calm summary and two choices: start five minutes on one thing, or a **fresh start** that moves every overdue task to tomorrow morning. `last_active` moves on writes only. API: `/api/comeback`.

**Week plan**
: Up to three tasks picked for the week, each with a cue, on `weeklyReviewDay` (and the 1st of the month). API: `/api/week/plan`.

**Avoidance card**
: Offered on Today for a task that keeps slipping (snoozed or postponed 3 times in 14 days, dreaded and untouched for a week, or a repeat whose last two rounds were penalized): shrink it, split it, start five minutes, or tell your partner you're stuck. Hidden for 7 days on request. API: `/api/avoidance`.

**I'm stuck**
: A member tells their accountability partner they're stuck on a task: a notification for the partner and an item in the member's Needs you, no penalty, nothing changes. The member resolves it. API: `/api/tasks/{id}/stuck`, `/api/stuck`.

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
: Up to 14 days in any 30 when the allowance is full and no capacity is counted. Penalties and the ledger are unchanged. API: `/api/pause`, CLI: `bounty pause`.

**Heads-up**
: One notification when the forecast allowance falls 30% or more within a week, once per binding deadline.

**Temptation bundle**
: An app's item (`item`, the app's own name for it, or anything in the app) tied to a task: free while a work session on that task runs. Apps see it in `/api/v1/allowance` `bundles` with a `session`; usage reported with that session doesn't count toward the allowance. Never the ledger. API: `/api/tasks/{id}/bundles`, CLI: `bounty bundle`.

