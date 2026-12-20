# Bounty

A todo app where finishing tasks earns points, and your other apps cost points to use.

Put a bounty on each task ("Clean the kitchen: 30 points"). Check it off and the points are yours. Apps you pair with Bounty spend them: with [Narrate](../narrate), 30 points buy 90 minutes of audiobooks. When the points run out, the apps stop until you earn more.

- **Todo:** custom points per task, due dates with reminders, penalties for missing them, repeating tasks and habits, projects with sections, sub-tasks, labels and priorities.
- **Members, separate wallets:** a household or team shares one server; everyone has their own tasks, apps and points.
- **An accountability partner:** someone you trust hears about every task you miss, except the ones labelled `#private`. Misses on tasks they gave you come first. They have no other powers over your tasks or points.
- **Offers:** members you've added, your partner, or anyone with an invite link you made can offer you a task. It joins your list only when you accept it, and you can change its points or penalty first.
- **Debt:** penalties can take your balance below zero. Every paired app stays locked until you're back above zero (unless the allowance is on).
- **Pressure and recovery:** calm overdue notices with a rescue window, a welcome-back screen after time away, five-minute starts, help with tasks that keep slipping, and an optional daily **allowance** of app time that shrinks as deadlines close in. See [Pressure and recovery](#pressure-and-recovery).
- **Apps own their prices.** Each app decides what costs points and how much. Bounty is the wallet.
- **Self-hosted:** one small server (Mac or NAS) with SQLite. Other members reach it over Tailscale.
- **Everywhere:** a web app (installable PWA), an Android app, a Mac app, the `bounty` CLI, and notifications by web push, Android, Mac or [ntfy](https://ntfy.sh).

## Features

New here? The app has a walk-through: **Guide** in the sidebar (Browse on a phone, `g g`, or `bounty guide`). Each part has things to try, ticks itself off once you've done them, and **What's new** lists each new feature.

**Tasks**
- A custom point value per task, with notes, a priority (P1 to P4) and any number of labels.
- Projects, nested up to 4 levels, with sections, colors and favorites (listed first). Archive a project once nothing in it is open; deleting one leaves its tasks with no project.
- Sub-tasks up to 4 levels deep. Each pays its own points: finishing a parent leaves its sub-tasks open, and deleting one moves its sub-tasks up a level. They move with their parent.
- A planned time and a duration (when you mean to do it) apart from the due time (the deadline that can cost a penalty). Order tasks by hand within a project.
- Due times, with a reminder before they pass (default 60 minutes), and as many reminders per task as you like: at a time (once or repeating until it's done), some time before it's due, or on arriving at or leaving a place (Android). See [Reminders](#reminders).
- A penalty per task, charged once when it goes overdue. It defaults to half the points.
- Repeat rules: `daily`, `every:N`, `weekly:MO,WE` and `monthly:D`. The next one is created when an occurrence is done or missed.
- Undo a check-off any time.
- Comments and files on a task: your own notes, with attachments (photos, receipts, PDFs) up to 100 MB each. An activity log records who created, changed, finished, commented on or deleted each task.
- Streaks for repeating tasks: the current and best streak, "9 of the last 10", and a dot per occurrence (on time, late, missed, rejected).
- Insights: tasks completed per day and week, points earned and spent, on time vs late vs missed, and per project (open, completed, overdue, progress, a 28-day burn-down, recent activity). Charts are plain SVG with a table view. `bounty insights [--project X] [--days N]`.
- Daily and weekly goals (tasks completed) with goal streaks, shown on Today, in Habits and in Insights; optionally a notification when you reach the daily goal. Days off (weekdays) and vacations pause goal and habit streaks without breaking them; penalties still apply. `bounty goals`, `bounty daysoff`.
- Capture from anywhere: press `q` or `c` in the web app (Ctrl/Cmd+K opens search and commands), use the installed app's "Capture" shortcut, or on Android share text to Bounty or use the launcher shortcut. Offline captures queue on the device and sync later without duplicates.
- Filters in a Todoist-style language, run on the server: `today | overdue`, `@Work & p1`, `#errand & next 7 days`, `!subtask & no date`, `points > 10`, `search: passport`, with `&`, `|`, `!`, parentheses, and `,` for several lists at once. Projects are `@project` (`@@project` with its sub-projects) and labels `#label`, the same as in one-line capture (Todoist has them the other way round). Save a filter with a name, colour and favourite; favourites sit in the sidebar. `bounty filter run 'today | overdue'`.
- Search over task titles, notes and comments (SQLite FTS5): `/` in the web app, or `bounty search passport`.
- Each project and saved filter is a list, a board (columns are sections, or a filter's groups, or priorities) or a calendar (month or week); the choice is kept on the server. Drag tasks to reorder them, onto a column or section, onto a project in the sidebar, or onto a calendar day; drop one across the middle of another to make it a sub-task.
- Most of a task is set without typing. Drag a task (with a mouse; on a phone hold it a moment, then move, or swipe it left) and it turns into a ball, and a dock of targets opens: finish, open, delete, a priority, a project, the next eight days and an analog clock (the angle is the time; inner ring AM, outer PM). Hover a day for a moment and it sticks, then carry on to the clock to set day and time in one drag; the Deadline / Plan for switch picks which date it sets. On each row the flag and the points are cyclers: click (tap) to raise the priority or step the points up an effort scale (1, 2, 3, 5, 8, 13, 20, 30, 50), right-click (shift-click, or flick down on a phone) to lower; both wrap around. In the task pane, dates, times, points, penalty, priority, repeat, duration, project, section, labels and reminders are chips and a clock, each with an exact input for typing. Files dragged from the computer onto a row are attached to it.
- Select several (shift/cmd-click or `x`; on a phone, hold a task and let go) to complete, reschedule, move, prioritise, label or delete them at once (`bounty bulk`).
- One-line capture: `gym mon wed fri 6pm 40p #health` becomes a weekly task worth 40 points. The server reads it, so the web app, the CLI and Android agree. Natural phrasing works too: `call mom tomorrow at 6 pm 10 points project home`. Everything you add lands in the Inbox unless you name a project; a line without points waits there, with a row of points to tap. **All tasks** shows every open task and every line still without points together, grouped by project, date or points. See [Quick capture](#quick-capture).

**Points**
- An append-only ledger: earn, revoke, penalty, spend and adjust. The balance is the sum, and mistakes are fixed with new entries.
- Debt is allowed. At a balance of 0 or less, paired apps must stop paid usage.

**People**
- Members: the first account is the admin, who adds and removes the others. Others can also sign up from the login screen: the admin lets anyone sign up (the default), only people with a join link, or nobody. Each member has their own tasks, inbox, apps and wallet; nobody sees anyone else's.
- Accounts: change your name and password, see where you're signed in and sign out anywhere (Settings › Account, `bounty account`, `bounty password change`, `bounty sessions`). A sign-in unused for 90 days ends by itself, and too many wrong passwords lock a name for a few minutes. Forgot your password? The admin makes a one-time reset link (Settings › People › Reset password, `bounty password link NAME`); an admin who forgot theirs runs `bounty recover NAME --data DIR` on the server. Several people can share one browser or app: Settings › Account › Add another account, then switch.
- Leaving: the admin closes a member's account, or you close your own. Its data stays (the admin can reopen it), but nobody can sign in, its apps stop, nothing is charged or sent, and partners and shared projects let go of it. An account with no data can be deleted. The admin hands the role to another member before leaving (`bounty members hand-over NAME`).
- An optional accountability partner per member (Settings › People, `bounty partner set NAME`). They have to accept first (`bounty partner accept NAME`), and can step down later (`bounty partner leave NAME`). When you miss a task (the penalty is charged, or you delete it while overdue) they get a notification and see it on their Partner page, with the misses on tasks they gave you first. Label a task `#private` to keep it to yourself. That's all they get: no approvals, no edits, no access to your lists or points.
- Contacts: the members you add (Settings › People, `bounty contacts add NAME`) can offer you tasks. It's one-way, and your partner always can.
- Blocks: block a member (Settings › People, `bounty blocks add NAME`) and every tie between you ends (partner, contacts, shared projects, pending offers), they can't make new ones, and you drop out of their member list. They aren't told. The admin can also show members only the people they're connected to (`bounty settings set memberList connected`).
- Get your own open tasks back from a day's backup (Settings › Data, `bounty backup restore NAME`); nobody else's data is read, and your points don't change.
- Offers: a contact, your partner (assigning a task), or anyone with an invite link can propose a task. You accept or decline each one, and can change the points, the penalty or the due time when you accept. A link can't suggest a penalty. When a task someone gave you is finished, they hear about it (never about a miss; that's your partner's).
- Shared projects: share a project with other members (its **Share** button, `bounty share add House sam`). Everyone in it adds their own tasks and sees everyone's (not `#private` ones), gives each other tasks in it as offers, and takes what's up for grabs. Each task stays its member's, with their own points; nobody can change anyone else's.
- The bounty board: post a task for anyone who added you (or for a shared project's members); the first to claim it gets it on their list (`bounty board post "Wash the car" -p 30`, `bounty board claim 4`).
- Focus together: start a session that people you know can see and join, each on their own task, never seeing what the others work on (**Focus together**, `bounty start 12 --together --invite sam`, `bounty focus join`).
- Share a template: give a member their own copy of one of yours (`bounty templates share "Weekly reset" --to sam`).
- Your partner also sees tasks you keep postponing (moved later twice in two weeks; a note on the third time), not `#private` ones (`bounty postponed`).

**Apps**
- Pair an app with a 6-digit code you approve, and revoke it any time. It spends your points only.
- Spends are always recorded, even below zero, and retries count once (`idem_key`).
- JavaScript and Python SDKs, a Claude Code skill that wires Bounty into an app, and an OpenAPI contract.

**Everywhere**
- A web app (installable PWA), an Android app, a Mac app (menu bar wallet, ⌃⌥B capture), and a `bounty` CLI with `--json` output for every feature.
- Notifications by web push, Android, Mac and ntfy.
- Optional AI with your own Claude API key: free text or voice into proposed tasks, and lists asked for in plain English. Off until you add a key, and you see exactly what's sent first.

**Your data**
- Export everything as JSON (tasks, points history, inbox, offers, templates, streaks, settings without secrets), or your tasks as CSV.
- Import a Todoist project's CSV export, or a Bounty JSON export. Re-importing the same file adds nothing twice, there's a dry run, and an import never touches your points.
- Templates: save a project's open tasks as a named template, and apply it later with due times relative to then.
- A database backup every day, the newest 14 kept.
- A calendar feed (ICS URL) of your open tasks for Proton, Google or Apple Calendar, on its own port so it can be public while the rest stays private.

## Pressure and recovery

Built to help you get going again rather than to punish slipping. Everything here is per member and in Settings › Pressure and recovery (`bounty recovery show | set KEY VALUE`).

- **Overdue, calmly.** When a task with a penalty goes overdue you get one quiet notice: "It happens. Re-plan it within 2 hours and there's no penalty." **Re-plan** offers a fresh-start time (this evening, tomorrow morning, the weekend, Monday, the 1st), the smallest next step and a cue. The rescue window is `rescueHours` (default 2); after it, the penalty is charged and your partner hears about the miss. `bounty replan 12 --to tomorrow --first-step "open the doc"`.
- **Effort, dread, first step, cue.** `write report ~2h d4 > open the outline` in quick add. The first step shows on the row and in reminders; AI can suggest one.
- **Five-minute start.** Start 5, 15 or 25 minutes on a task; stopping early is fine. A bar under the header keeps time. `bounty start 12`, `bounty stop`.
- **Welcome back.** After two days away (`comebackDays`), the app opens with "Welcome back." and two choices: start five minutes on one thing, or a fresh start that moves everything overdue to tomorrow morning. After three days, one gentle note ("Nothing is on fire"), at most three in a row.
- **Plan the week.** Sunday evening (and the 1st), pick up to three things and say when you'll do each. `bounty week plan 12 15 --cue 12="Tue after lunch"`.
- **Slipping tasks.** A task snoozed or postponed three times, dreaded and untouched for a week, or a habit missed twice gets a card on Today: make it smaller, split it, start five minutes, or tell your partner. **I'm stuck** tells your partner without any penalty.
- **The allowance** (off by default; `bounty recovery set allowanceMode on`). Your apps get minutes a day instead of only points: 120 when things are calm, down to a floor of 20 as deadlines close in, from how much work is due by each deadline against your focus time (`focusMinPerDay`, `workWindow`, days off). It never falls within a day and falls at most a quarter from one day to the next. Work sessions give up to 30 minutes back. Past the allowance, points buy more time at a price that rises with pressure (`pointsExtend`), and debt no longer locks apps (`gateOnDebt` off). Apps see only the minutes and a short note, never your tasks. `bounty allowance explain`, `bounty pause --days 7` (a hard week: the full allowance, up to 14 days in any 30).
- **Temptation bundles.** Tie an app's treat to a task ("podcasts while I clean the kitchen"): it's free, outside the allowance, only while a work session on that task runs. In the task pane, or `bounty bundle add 12 --app Narrate --item podcasts`.

`scripts/pressure_sim.py --member NAME` replays your own history through the model (a table, the largest one-day drops, and an SVG) to tune the constants before you turn the allowance on.

## Quick capture

Press + (or `q`) and type a line (or `bounty inbox add ...`). A word or phrase counts only when it matches exactly, so everything else stays in the title. Pills under the line show how it will be read (`bounty parse ...` does the same from the CLI); × removes one. Or skip the syntax: the buttons below (Due, Plan, Points, Project, Priority, Labels, Repeat, More) set the same things with a tap and win over the line. Enter adds and the sheet stays open for the next task; Shift+Enter starts a new line, and long text goes to Assist.

| Write | Meaning |
|---|---|
| `40p`, `40pts`, `40 points`, `for 40 points`, `worth 40 pts` | points. A line with points becomes a task right away; without them it waits in the Inbox for its points. |
| `!8`, `penalty 8`, `penalty of 8`, `8 penalty` | penalty if missed |
| `#label`, `@project`, `/section`; `label x`, `tag x`, `project x`, `in project x`, `section x` | labels, a project and a section of it (made if new; names match ignoring case; one word). Without a project a task goes to the Inbox. |
| `p1`…`p4`, `priority 2`, `priority high`, `high priority` | priority (p1 or urgent highest; p4, low or none, the default) |
| `6pm`, `6 pm`, `at 6:30pm`, `18:00`, `noon`, `midnight` | time of day (default 23:59) |
| `today`, `tomorrow`, `tmrw`, `fri`, `on fri`, `by fri`, `next fri`, `2026-12-24`, `12/24`, `+2h`, `in 2 hours`, `in 3 days`, `in a week` | when. A weekday means the next one. |
| `tonight`, `tomorrow morning` (`afternoon`, `evening`, `night`), `next week`, `this weekend` | 8pm today; 9am, 3pm, 6pm, 8pm on that day; the coming Monday; the coming Saturday |
| `daily`, `everyday`, `every weekday`, `every 2 days`, `every tue`, `weekly`, `monthly`, `weekly:MO,WE`, `monthly:15` | repeat |
| `mon wed fri` | two or more weekdays repeat weekly on those days |
| `plan:sat`, `plan:tomorrow@2pm`, `plan:2027-01-05@18:30` | planned for: when you mean to do it (9am without a time). Unlike the due time it costs nothing if it slips. |

Times are read in your timezone setting. To keep a line exactly as typed, use `bounty inbox add --literal`.

## Capture from anywhere

| Where | How |
|---|---|
| Web app (desktop) | `q` or `c` opens quick add, `/` or Ctrl/Cmd+K searches, `g t` / `g u` / `g n` go to Today, Upcoming, Needs you. `?` lists them all. |
| Installed web app | The "Capture" app shortcut opens `/#capture`, and Share > Bounty hands over text where the browser supports share targets. |
| Android | Share text to **Bounty** from any app, or use the **Capture** launcher shortcut (long-press the icon; drag it out to pin it). No need to open Bounty first. |
| Mac | Press **⌃⌥B** anywhere for a capture line over whatever app is in front (Enter adds, Esc closes; it shows how the line will be read as you type), or type into the line in the menu bar. |
| Terminal | `bounty inbox add ...` |

**Offline:** every capture is saved on the device first, with an `idem_key` and the time you typed it, then sent when Bounty is reachable. Retries count once, and "tomorrow" means the day after you typed it, not the day it synced.
- Web: a queue in the browser, sent on reconnect or every 30 seconds. The page itself loads offline only over https or localhost, because browsers allow service workers only there.
- Android: a background job that waits for a connection, so it works with the app closed and over plain http. If you're logged out it tells you.
- Mac: lines wait in `~/Library/Application Support/Bounty/capture-queue.json` and go out on the next check (every minute, on waking from sleep), also over plain http. The menu bar says how many are waiting, and if you need to sign in.
- CLI: unsent lines wait in `~/.config/bounty/queue.json`. They go out before your next `inbox add`, or with `bounty inbox sync`.

A global shortcut that works outside the browser isn't something a web page can register: use the Mac app's ⌃⌥B, or bind `bounty inbox add` in your launcher (Raycast, Alfred, a macOS Shortcut).

## Your data

**Export.** Settings › Data › Download JSON or CSV, or `bounty export [--format json|csv] [-o FILE]`. The JSON holds everything except secrets (the ntfy token, the web push private key, password and token hashes). The CSV has one row per task; cells that a spreadsheet would run as a formula get a leading `'`.

**Import.** Settings › Data › Import, or `bounty import FILE [--points N] [--dry-run]`.
- *Todoist:* in Todoist, open a project's menu and choose "Export as a template" to get a CSV. Each task row becomes a task in the project named after the file (or `--project`). `@label` becomes a tag, a section becomes a tag, a comment is added to the notes, a subtask notes its parent, and dates like `every monday`, `tomorrow at 5pm` or `Jan 15 2030` are read like quick capture. A date Bounty can't read is kept in the notes. Unknown columns are ignored.
- *Points:* Bounty tasks need points. A task whose title says `40p` gets 40; the rest get `--points`, or wait in the inbox if you give none. Imported Todoist tasks have no penalty unless you pass `--penalty`.
- *Bounty JSON:* its open tasks and open inbox items. Finished tasks and the points history are not imported: a backup, not an import, restores a whole Bounty.
- Importing the same file twice adds nothing the second time. An import never writes to the ledger, and a task that is already overdue when it arrives is never charged a penalty.

**Templates.** On a project's list, "Save as template" keeps its open tasks with their due times as offsets from now. "Apply template" (on a project, or in Settings › Data) creates them again, due relative to the moment you apply it. A task that was overdue when saved keeps its time of day and lands in the next 24 hours. CLI: `bounty templates ls | save NAME --project P | apply NAME | rm NAME`.

**Files.** Attachments live in `files/` next to the database (or `BOUNTY_FILES_DIR`), stored once per content under their SHA-256, never under the name they were uploaded with. Uploads stream to disk, so a big file doesn't need the RAM; the limit is 100 MB each, and the admin changes it with `bounty attach limit MB`. They download only for a member who can see the task, and always as a download (never shown in the app's origin), so an uploaded HTML or SVG file can't run. Deleting a task, a comment or the last attachment pointing at a file deletes the file. The JSON export lists attachments (names, sizes, SHA-256) but doesn't contain the files.

**Backups.** Once a day Bounty writes `backups/bounty-YYYYMMDD.db` next to its database using SQLite's online backup, and keeps the newest 14. "Back up now" (or `bounty backup now`) makes an extra one; `bounty backup ls` lists them. To restore, stop Bounty, copy a backup over `bounty.db` and delete any `bounty.db-wal` beside it. The backups hold the database only: back up the `files/` folder (attachments) with the rest of the data folder.

## Reminders

Open a task and add reminders under **Reminders** (or `bounty remind add`). A task can have several:

- **At a time**, once or again every 30 minutes, hour or day until the task is done.
- **Before it's due**: when it's due, 10 or 30 minutes, an hour, a day, or any time before. Move the due time and these move with it.
- **At a place** (Android only): on arriving at or leaving a place, within a radius. The server never fires these; the Android app watches the place with a geofence.

A task without time reminders of its own still gets your **default reminder** (Settings › Notifications: minutes before due, 60 unless you change it), exactly as before. Adding a time reminder replaces the default for that task; a place reminder doesn't.

Reminders go wherever your notifications do. A web push reminder has **Complete** and **Snooze** buttons (10 minutes, and 1 hour where the browser shows a third button); they act with the browser's login. An Android reminder has **Complete**, **Snooze 10 min** and **Snooze 1 h** buttons (a place reminder only **Complete**); they act with the app's login, and wait for a connection if there's none. An ntfy reminder has an **Open task** button: an ntfy action that changes something would need a login token inside the message, and a public ntfy topic is readable by anyone who knows its name, so Bounty doesn't send one. When the next round of a repeating task is made, it gets the same reminders (a reminder at a time moves with the due time).

```sh
bounty remind add 12 --before 30m            # 30 minutes before task 12 is due
bounty remind add 12 --at "tomorrow 9:00" --every 1h   # and every hour after, until it's done
bounty remind add 12 --place Gym --lat 52.37 --lng 4.89 --radius 200 [--leave]
bounty remind list [12] [--kind location] | rm 5 | snooze 5 --for 1h
bounty remind edit 5 --before 2h              # change a reminder (its kind stays)
```

**Place reminders on Android.** The Android app reads your place reminders each time it checks in (every 15 minutes, and right after you add one in the app) and registers up to 100 places with Android. The first time you have one, it asks for your location, then for "Allow all the time" so reminders fire with the app closed. Your location stays on the phone; only "this reminder fired" goes to the server. For reliable delivery, exempt Bounty from battery optimisation (Settings › Apps › Bounty › Battery › Unrestricted): Android may otherwise delay geofence events by several minutes, and some phone makers stop background apps altogether. Turning location off pauses them.

## Calendar feed

Settings › Calendar makes a feed link (or `bounty calendar add [--privacy busy|title|full]`). Subscribe to it from your calendar ("add calendar from URL" in Proton Calendar). Each open task with a due time is an event, 30 minutes long or all day when it has no time; finished tasks drop out. Choose what each link shows: `busy` (just "Busy"), `title` (the default) or `full` (title, notes, points, project and tags). The link is shown once; revoke it or make a new one at any time (`bounty calendar revoke ID | regenerate ID`).

The feed is served by a second, separate listener that answers only `/cal/<token>.ics`: no web app, no API, no cookies, and a per-address rate limit. Turn it on with `bounty serve --calendar-port 8778` (or `BOUNTY_CALENDAR_PORT=8778`); the Docker image does this. Feed tokens (`bty_cal_…`) reach only the feed, and no other token reaches it.

**Making it reachable for Proton.** Proton's servers fetch the feed, so it has to be on the internet. With [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) you can publish only the calendar port:

```sh
tailscale funnel --https=8443 8778     # https://<machine>.<tailnet>.ts.net:8443 → the calendar listener
bounty settings set calendarUrl https://<machine>.<tailnet>.ts.net:8443
```

- This exposes the calendar port to the internet. Anyone with a feed link can read what that link shows, so prefer `busy` or `title`, and revoke a link you've shared by mistake.
- The rest of Bounty (port 8777) stays on your tailnet. Never funnel 8777.
- Funnel serves only public ports 443, 8443 and 10000, and needs MagicDNS, HTTPS certificates and the `funnel` node attribute in your tailnet policy file.
- Proton doesn't publish how often it refreshes a subscribed calendar, and it can take hours. The feed asks for every 15 minutes, but the calendar app decides.
- On a NAS, Tailscale has to run where it can reach port 8778 (on the NAS itself or in a container next to Bounty). This setup has not been verified on UGOS (UGREEN's NAS OS).

## AI (optional)

Off until you add a Claude API key (from the Anthropic Console) in Settings › AI, or with `bounty ai key set`. The model runs at Anthropic, not on your server. While AI is off, Bounty never contacts Anthropic and no AI buttons appear.

- **Assist:** type or say something like "renew my passport before March, call mom on Sunday, gym three times a week" and press **Assist** in quick add. There is no length limit: dump everything on your mind and Claude picks out the tasks. Claude proposes one quick-add line per task, Bounty reads each line with its own parser, and you tick the ones to keep and adjust their points. Claude sets each task's due date (only for a real deadline), a planned date (spread over your lighter days, never a day off) and points on your own scale: it sees your recent tasks' titles and points, how many tasks are due or planned on each of the next three weeks' days, your days off and goal, and your points earned and spent per day. Lines with points become tasks; the rest wait in your inbox.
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

## Accessibility

The web app works with a keyboard alone and with a screen reader.

- **Keyboard:** Tab reaches every control, and the focused one always has a visible ring (light and dark). Press `?` for the shortcuts: `q` adds a task, `/` or Cmd/Ctrl+K searches, `g` then a letter goes to a screen, `j`/`k` move between tasks, `e` or Enter opens one, `x` selects it, `m` moves it, `d` reschedules it, `1`–`4` set its priority, Alt+↑/↓ reorder it, `z` undoes the last finish, and `g` then `1`, `2` or `3` focuses the sidebar, the list or the open task (each pane's title shows its number). `m` and `d` are also how you move a card on a board or a task on the calendar without dragging. Escape closes whatever is open (search, a dialog, the task pane, a menu) and puts focus back where you were. The `?` dialog also turns single-key shortcuts off (for voice control); Escape, Enter, Delete and Cmd/Ctrl+K keep working.
- **Screen readers:** buttons and links have names (a task's circle says "Finish *task title*"), the current screen is marked in the tab bar and the sidebar, and messages ("+40 points", "3 selected") are read out without moving focus. On a phone, the task pane is a dialog: the page behind it is out of reach until it closes.
- **Display:** a terminal look (tiled panes, monospace JetBrains Mono, served from the app itself) in Catppuccin Mocha (dark) or Latte (light), with text that meets WCAG AA contrast in both; Settings › Appearance picks light, dark or the system's choice. Status is never colour alone: overdue rows say `[late]`, a wallet at 0 or below says `[locked]` (`[debt]` below 0). Animations stop when the system asks for reduced motion. On a touch screen every control is at least 44px tall, and the layout keeps clear of notches and the home indicator.

`tests/test_a11y.py` checks the parts that can be checked without a browser (names, landmarks, focus rings, reduced motion, touch sizes, theme contrast). Headings inside some cards still skip a level (h1, then h3).

## Repository

| Path | What |
|---|---|
| `server/` | The Bounty server (FastAPI + SQLite), the web app (`src/bounty/static`) and the `bounty` CLI |
| `sdk/openapi.yaml` | The app API contract: pairing, wallet, spend |
| `sdk/js/` | JavaScript SDK (`@bounty/sdk`): zero dependencies, ES module and a `window.BountySDK` build |
| `sdk/python/` | Python SDK (`bounty-sdk`, needs httpx) |
| `skills/bounty-integrate/` | Claude Code skill that adds Bounty to any app's source code |
| `android/` | Android app: the web app, notifications with the app closed, and place reminders |
| `macos/` | Mac app: the web app in a window, notifications, the wallet in the menu bar, and ⌃⌥B capture |
| `deploy/` | Dockerfile and docker-compose for a NAS |

## Run it

```sh
cd server
uv run bounty serve --host 0.0.0.0        # http://<this machine>:8777; data in ~/.bounty (or --data DIR)
```

Open it in a browser and create the first account (the admin), or run `uv run bounty setup NAME`. On a NAS, use `deploy/docker-compose.yml`. GitHub Actions builds the image to `ghcr.io/<owner>/bounty`.

**Members and partners.** Invite people to your tailnet; they open `http://<machine>:8777` and pick "New here? Create an account" (or run `bounty signup NAME`). Settings › People › Joining (or `bounty settings set signup open|invite|closed`) decides who may sign up: anyone who reaches the server (the default), only people with a join link, or nobody. Any member can make a single-use join link, good for 7 days (`bounty join add sam`); the admin sees and revokes all of them. The admin can still add members by hand in Settings › People (or `bounty members add NAME`). Each member picks their accountability partner and the contacts who may offer them tasks in Settings › People (or `bounty partner set NAME`, `bounty contacts add NAME`). Upgrading keeps everything: a one-owner Bounty's owner becomes the admin, a reviewer becomes the accountability partner, tasks awaiting review count as approved, and pending change requests are cancelled. Tailscale and Mullvad can run side by side, and Tailscale also offers Mullvad exit nodes.

**Notifications.**
- **ntfy:** each member sets their own topic under Settings › Notifications, and subscribes in the ntfy app. Delivery is instant and works anywhere.
- **Web push:** Settings › "Enable notifications on this device". Browsers allow it only over HTTPS or on localhost. `tailscale serve --bg 8777` gives you HTTPS on your tailnet.
- **Android app:** checks every 15 minutes, using your login. Reminders have Complete and Snooze buttons. It also fires place reminders (see [Reminders](#reminders)).
- **Mac app:** checks every minute while it runs (closing the window leaves it in the menu bar), using your login. Reminders have Complete and Snooze buttons.
- **From the CLI:** `bounty notify ls` shows your latest notifications; `bounty notify test` sends one.

**Android.** Install `bounty.apk` from the [latest release](https://github.com/Ovation-SWE/bounty/releases/latest) (allow your browser or file manager to install apps when Android asks). It asks for your server's address once. After that it **updates itself**: every push to `main` that changes `android/` builds a new release (`.github/workflows/android.yml`), and the app checks for one every 6 hours and when you open it. It offers the update in a notification and a dialog; **Settings › This device › Check for updates** checks now. The first update asks you to allow installs from Bounty, then shows Android's confirm screen (and maybe a Play Protect prompt: "Install without scanning" is under "More details"). On Android 12 and later, updates after that install without a tap. Bounty restarts after an update; your data lives on your server.

Updates only install over an app signed with the same key. CI signs with the release key in the repository secrets `ANDROID_KEYSTORE_B64` (the keystore, base64), `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`. To build the same app locally, put that key's details in `android/keystore.properties` (gitignored: `storeFile`, `storePassword`, `keyAlias`, `keyPassword`) and run `cd android && ./gradlew assembleRelease` (it needs a JDK: `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"`). Without it, local builds are signed with your debug key and can't update a release build, or be updated by one. Back the keystore up: lose it and every phone has to uninstall and reinstall once.

**Mac.** Download `Bounty-mac.zip` from the newest `mac-…` [release](https://github.com/Ovation-SWE/bounty/releases), unzip it and move Bounty to Applications (the first time, right-click › Open), or build it with `macos/scripts/build.sh --install` (needs Xcode or its command line tools; macOS 14 or later), which copies it to /Applications and opens it. Either way it **updates itself when it starts**: every push to `main` that changes `macos/` publishes a release (`.github/workflows/mac.yml`, never marked "latest", which is Android's), and each launch looks for a newer one, checks its checksum and signature, swaps it in and restarts, with "Updating to Bounty 1.N…" at the bottom of the window. While running it checks every 6 hours and gets the next one ready for when you quit. **Bounty › Check for Updates…** (or Settings › Notifications) checks now. To update from somewhere else, `defaults write app.bounty.mac updateManifest https://…/mac-version.json`. On first launch it asks for your server's address (the same one you'd open in a browser, e.g. `http://nas.tailnet.ts.net:8777`), checks that a Bounty answers there, then shows the sign-in page. **Bounty › Change Server…** (or Settings › Notifications › Change server) links it to another one. What it adds to the web app:
- **Notifications** while the app runs, even with the window closed: the same ones as ntfy and web push, with **Complete**, **Snooze 10 min** and **Snooze 1 h** on reminders. macOS asks once for permission.
- **The menu bar:** your balance, overdue / today / needs-you counts, the daily goal, and a capture line.
- **⌃⌥B** opens quick capture from any app, and **⌘1** to **⌘5** go to Today, Upcoming, Inbox, Needs you and Points.
- **Speech to text** with Apple's recognizer, on the Mac where macOS supports the language: the microphone in quick add (shown with AI on, as in a browser) and in the ⌃⌥B line (**⌘D**, always; it stops after a pause and leaves the line for you to check). macOS asks once for the microphone and speech recognition.
- Exports and attachments download to ~/Downloads; links to other sites open in your browser.

Like the Android app it stores no token: native calls use the window's session cookie, so signing out in the window signs out everything. Builds are signed ad hoc unless you give a signing identity: `BOUNTY_SIGN_IDENTITY` for `build.sh`, or the secrets `MAC_CERT_P12_B64`, `MAC_CERT_PASSWORD` and `MAC_SIGN_IDENTITY` for CI (a Developer ID, or a self-signed code-signing certificate). With one signer, macOS keeps the microphone permission across updates (ad hoc, it asks again after each), and an installed copy accepts only updates signed the same way.

## The CLI

```sh
bounty login me --url http://nas:8777
bounty add "Clean the kitchen" -p 30 --due "today 20:00" --project Home -t chore
bounty add "Gym" -p 40 --due "tomorrow 18:00" --repeat weekly:MO,WE,FR --penalty 20
bounty ls                       # open tasks (--all, --project, --inbox, --label, --priority, --sort, --search)
bounty add "Weed" -p 5 --project Home --section Garden --label outside --priority 2 --scheduled "tomorrow 9:00" --duration 45
bounty add "Pull roots" -p 1 --parent 12   # a sub-task of #12
bounty move 12 --project Work --index 0      # sub-tasks follow; --inbox, --section, --parent, --top
bounty projects ls | add NAME [--parent P] | edit NAME [--name --color --favorite --archive --position] | rm NAME
bounty sections ls [--project P] | add PROJECT NAME | edit ID [--name --position] | rm ID
bounty labels ls | add NAME | edit NAME [--name --color --favorite] | rm NAME
bounty done 12                  # check it off: +30 points
bounty undo 12                  # take a check-off back
bounty balance                  # Balance: 30 pts
bounty history
bounty edit 7 --penalty 0 | rm 7      # applies at once; deleting an overdue task still counts as missed
bounty streaks                                                                # how each repeating task is going
bounty inbox add gym mon wed fri 6pm 40p #health                              # one line: a repeating task
bounty inbox sync                                                             # send captures saved while offline
bounty inbox add call the dentist                                             # capture now, no points yet
bounty inbox ls | file 4 -p 10 --due "tomorrow 9:00" | rm 4                  # decide later
bounty offers send "Walk the dog" -p 20 --to sam --penalty 8                # sam must have added you (or chosen you as partner)
bounty offers ls | accept 3 -p 25 --penalty 5 | decline 3 --note "not this week"          # you answer
bounty invites add Sam                                                        # a link anyone can use to offer you tasks
bounty adjust -- -10 "skipped the gym"                                        # correct your own points
bounty members ls | add sam | rm sam | close sam | reopen sam | hand-over sam   # the admin's member list
bounty account show | rename Sam | close | delete                             # your account
bounty password change | link sam | reset LINK                                # change, or reset with the admin's link
bounty recover me --data ~/.bounty                                            # on the server: a reset link for anyone
bounty sessions ls | end 4 | end-others                                       # where you're signed in
bounty blocks ls | add sam | rm sam                                           # no ties of any kind with someone
bounty backup mine | restore bounty-20261218.db [--dry-run]                   # your own tasks back from a backup
bounty signup sam [--join LINK]                                               # create your own account
bounty join add sam | ls | revoke 3                                           # join links: let someone sign up
bounty partner show | set pat | clear | accept sam | decline sam | leave sam | failures   # partners, who must accept
bounty contacts ls | add sam | rm sam                                         # who may offer you tasks
bounty share ls | show House | add House sam | rm House sam | rm House | people House   # shared projects (rm with no name: leave)
bounty board ls [--project House] [--mine] | post "Wash the car" -p 30 [--project House] | claim 4 [-p 25] | withdraw 4
bounty offers send "Fix the tap" -p 20 --to pat --shared House                  # in a shared project: no contact needed
bounty focus ls | join 7 12                                                   # join a focus group with your task #12
bounty postponed                                                              # what keeps moving later (your partner sees it)
bounty failures                                                               # what you missed (and whether your partner sees it)
bounty apps ls | approve 123456 | revoke 2
bounty settings set ntfyTopic my-long-random-topic
bounty export -o bounty.json | export --format csv -o tasks.csv                # your data
bounty import Home.csv --points 5 --dry-run                                   # a Todoist project; drop --dry-run to import
bounty templates save "Weekly reset" --project Home | apply "Weekly reset" | ls | rm "Weekly reset" | share "Weekly reset" --to sam
bounty backup now | ls
bounty calendar add --privacy title | ls | set 1 --privacy busy | regenerate 1 | revoke 1
bounty comment add 12 "oven too, please" | list 12 | edit 3 "oven too" | rm 3            # your notes on a task
bounty attach add 12 receipt.pdf | list 12 | get 5 -o receipt.pdf | rm 5 | limit 200      # limit: the admin's, in MB
bounty activity [--task 12] [--limit 30] [--before ID]                                      # who did what, newest first
bounty replan 12 [--to tomorrow | --due "+2h"] [--first-step "open the doc"] [--cue "after lunch"]
bounty start 12 [--minutes 15] [--together] [--invite sam] | stop | work [--history]     # five-minute starts
bounty comeback show | fresh-start         bounty week show | plan 12 15 --cue 12="Tue after lunch"
bounty avoidance ls | hide 12              bounty stuck on 12 --note "no idea where to begin" | ls | resolve 3
bounty allowance show | explain | usage     bounty pause --days 7 | --end
bounty recovery show | set allowanceMode on
bounty bundle add 12 --app Narrate --item podcasts | ls 12 | rm 3              # free while you work on #12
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

**Allowance first.** When the member has turned the allowance on, gate on it and report usage; points become the price of time past it:

```js
const g = await bounty.gate();                  // {allow, reason, paid}; without the allowance: the points rule
if (!g.allow) return showMessage((await bounty.cachedAllowance())?.message ?? "Out of time for today.");
await bounty.reportUsage(60, "listening");      // every minute of real use; always accepted
if (g.paid) await bounty.spend(price * (bounty.cachedAllowance()?.priceFactor ?? 1), "listening");
```

**How the SDK behaves:**
- **Batched spends.** Spends go out about once a minute, each with an idempotency key, so a retry never double-charges.
- **Offline.** Spends and usage queue, and the gate uses the last allowance (until its `validUntil`) minus queued usage, or the last balance minus queued spends. They're sent when the app reconnects.
- **Proxy mode.** An app with its own server can keep the token there: `prefix: "/api/yourapp/bounty", auth: false` (see `skills/bounty-integrate/references/api.md`).

## Develop

```sh
cd server && uv run pytest                  # server, ledger, scheduler, CLI
cd sdk/python && uv run pytest              # SDK against a real in-process server
cd sdk/js && npm test
cd macos && swift test                      # Mac app (BOUNTY_TEST_SERVER + BOUNTY_TEST_TOKEN also run it against a server)
scripts/sync-skill-assets.sh                # after changing an SDK (CI checks with --check)
```
