# The Bounty guide

A walk through Bounty, one short part at a time. Each part has things to try: the links open the real screens, and Bounty ticks a part off by itself once you've done it. Read it in order, or jump to what you need.

## The idea
<!-- id=idea -->

Bounty is a todo list where every task carries a **bounty**: the points you get for finishing it. Your other apps (an audiobook player, a game, anything paired with Bounty) cost points to use. When your points run out, those apps stop until you earn more.

Three things follow from that:

- **You set the prices of your own work.** "Clean the kitchen" might be worth 30 points to you and 5 to someone else.
- **Apps set the prices of their own fun.** Bounty never learns what an app sells, only how many points it took.
- **Missing a deadline can cost you.** A task can carry a **penalty**, charged once if it goes overdue. Your balance can go below zero (debt), and then your apps stay locked until you climb back.

Everyone on the server has their own tasks and their own **wallet**. Nobody sees or changes anyone else's.

> **Try it:** look at the top of the screen: that number is your balance. [Open Points](#points) to see where it comes from.

## Finding your way around
<!-- id=around -->

**On a computer**, the sidebar on the left holds:

| Item | What's there |
|---|---|
| **Inbox** | Tasks without a project, and lines you captured that still need points |
| **Today** | What's due or planned today, plus anything overdue |
| **Upcoming** | The days ahead |
| **All tasks** | Every open task and every line still without points |
| **Needs you** | Offers waiting for an answer, things you're stuck on, anything that wants a decision |
| **Points** | Your balance, the history of every point, and your paired apps |
| **Habits**, **Insights**, **Finished** | How you're doing |
| **Partner**, **Board**, **Focus together** | Other people (Partner only once you have one) |
| **Guide** | This walk-through |
| **Projects**, **Filters**, **Labels** | Your own lists |
| **Settings** | Everything else |

The bell counts what **needs you**. The status bar at the bottom says in words what wants attention: `[locked]` at 0 points, `[debt]` below 0, how many tasks are overdue.

**On a phone**, the tab bar has **Today**, **Upcoming**, a **+** in the middle, **Browse** (everything else, the Guide included) and **Points**.

**It keeps up by itself.** What you do shows at once, before the server has answered; if the server says no, it goes back to how it was and a message says why. What you do on another device (or with `bounty`) shows within a second or so, with nothing to refresh. Opened again within a day, the app starts with your lists as you left them, even without a connection, and catches up from there. Logging out removes them from the device.

When Bounty itself was updated, a message at the bottom says **A new version of Bounty is ready**: press **Reload** when it suits you, or just open the app again later. For a script that follows your tasks, `bounty sync` gives everything once, and with `--since` and the token it printed only what changed.

> **Try it:** open Bounty on two devices and finish a task on one: it leaves [Today](#today) on the other.

> **Try it:** press `?` for every keyboard shortcut. `g t`, `g u` and `g n` jump to [Today](#today), [Upcoming](#upcoming) and [Needs you](#needs).

## Your first task
<!-- id=first-task check=task -->

Press **+** (or `q`). Quick add opens with one line to type in.

Type `Clean the kitchen today 8pm 30p` and press Enter. You've made a task:

- **Title:** Clean the kitchen
- **Due:** today at 8 pm
- **Bounty:** 30 points
- **Penalty:** 15 points (half the bounty, by default), charged once if it's still open after 8 pm

As you type, **pills** under the line show how Bounty reads it. Tap × on a pill if it guessed wrong; that word goes back into the title.

Rather not learn the syntax? Use the buttons under the line: **Due**, **Plan**, **Points**, **Project**, **Priority**, **Labels**, **Repeat**, **For** and **More** (notes, penalty, section). A button always wins over the line.

Enter adds the task and keeps quick add open for the next one. Shift+Enter starts a new line.

**A line without points** (`call the dentist`) doesn't become a task yet: it waits in the [Inbox](#inbox) with a **Set points** button (or drag it onto a points value in the dock). Nothing in the Inbox can cost you anything.

**Points like last time.** Once you've given a task like it points twice, quick add shows a dashed **"8 pts? like last time"** pill: tap it to use that value. The Inbox shows the same guess as **"8 pts?"**. It's only ever a suggestion, from your own tasks, and Bounty never suggests a penalty.

**A time that has passed.** Type “call mom today 9am” at 3pm and quick add says **“That was 6 hours ago.”** with a button, **Make it tomorrow 9:00 AM**: tap it to move the task to the next time that clock time comes round. Press Enter instead to keep the time you typed. `bounty parse` prints the same warning.

**Say it instead.** Where the browser, the Mac app or the Android app can turn speech into text, quick add shows a microphone (no AI needed). Say the line the way you'd type it, "call mom tomorrow at 6 pm 10 points", and the pills show what Bounty heard; press **Add**. On Android the phone's own speech sheet opens.

**Quick add starts where you are.** Opened on a project, a new task goes to that project (the pill shows it; × removes it), and the next one goes there too. On a label, the line starts with that label.

> **Try it:** [open quick add](#capture) and make a task with points. This part ticks itself off.

CLI: `bounty add "Clean the kitchen" -p 30 --due "today 20:00"`, or `bounty inbox add call the dentist` and later `bounty inbox file 4 -p 10`.

## Finishing tasks and earning points
<!-- id=finish check=finished -->

Click the circle on a task to finish it. The points land in your wallet at once. Changed your mind? **Undo** in the message that appears (or `z`, or `bounty undo 12`) takes the check-off back, and the points with it.

[Points](#points) shows your balance and history. Every movement is an entry that is never edited or deleted:

| Entry | When |
|---|---|
| earn | you finished a task |
| revoke | you undid a finish |
| penalty | a task went overdue |
| spend | an app used your points |
| adjust | you corrected your own points (**Adjust your points** on Points) |

Your balance is the sum. At 0 or below, paired apps stop.

> **Try it:** finish a task on [Today](#today), then look at [Points](#points).

## Quick capture, the fast way in
<!-- id=capture check=capture -->

Quick add understands a lot. A word only counts when it matches exactly, so everything else stays in the title.

| Write | Means |
|---|---|
| `40p`, `40 points`, `worth 40 pts` | points |
| `!8`, `penalty 8` | penalty if missed |
| `#errand` | a label |
| `@Home` | a project (made if new) |
| `/Garden` | a section of that project |
| `p1` … `p4`, `high priority` | priority |
| `6pm`, `at 6:30pm`, `18:00`, `noon` | time of day |
| `today`, `tomorrow`, `fri`, `next fri`, `12/24`, `in 3 days`, `+2h` | when it's due |
| `tonight`, `tomorrow morning`, `this weekend`, `next week` | 8pm today, 9am tomorrow, Saturday, Monday |
| `daily`, `every 2 days`, `every tue`, `weekly`, `monthly:15` | repeats |
| `mon wed fri` | repeats weekly on those days |
| `plan:sat`, `plan:tomorrow@2pm` | when you mean to do it; costs nothing if it slips |
| `~45m`, `~2h` | effort: how long it takes |
| `d4` | dread, 1 to 5 |
| `> open the outline` | the first step |
| `+Sam`, `+anyone` | give it away |

```
gym mon wed fri 6pm 40p #health
call mom tomorrow at 6 pm 10 points project home
write report fri ~2h d4 > open the outline 50p @Work
```

**Capture from anywhere**, so a thought never waits for you to open the app:

| Where | How |
|---|---|
| Web app | `q` or `c` |
| A list from anywhere | paste it on the page (or into an empty quick add): **Add N tasks?** makes one task per line, bullets and checkboxes dropped |
| Text or a link from another app | drag it onto Bounty: quick add opens with it |
| Installed web app | its **Capture** shortcut, or Share › Bounty |
| Android | share text to **Bounty**, the **Capture** launcher shortcut, or the **Capture** tile in Quick Settings (pull the shade down, edit the tiles, drag it in) |
| Mac | **⌃⌥B** from any app, the line in the menu bar, **Add to Bounty** in the Services menu (select text, right-click › Services), or text dropped on Bounty's Dock icon (one task per line) |
| Terminal | `bounty inbox add ...` |

Captures made offline wait on the device and go out once Bounty is reachable, once each. "Tomorrow" means the day after you typed it, not the day it synced.

> **Try it:** [open quick add](#capture) and type a line without points, like `call the dentist`. It lands in the [Inbox](#inbox).

## Projects, sections, sub-tasks and labels
<!-- id=organise check=project -->

- **Projects** hold related tasks, nested up to 4 levels, each with a colour; favourites sit at the top. Make one with **New project** or by naming it in quick add (`@Home`). Archive a project once nothing in it is open.
- **Sections** split a project into groups (**New section** on the project, or `/Garden` in quick add).
- **Sub-tasks** sit under another task, up to 4 levels. Each pays its own points; finishing the parent leaves them open. Drop one task across the middle of another to nest it.
- **Labels** cut across projects: `#errand`, `#health`. The label `#private` keeps a task's misses from your partner.
- **Priority** runs from P1 (highest) to P4 (none, the default).
- **Planned time and duration** say when you mean to do something, apart from the deadline. They never cost points.

Open a task (click it, or `e`) to see the **task pane**: notes, comments, attachments (drag a file from your computer onto a row), reminders, and an **Activity** log of everything that happened to it.

> **Try it:** [Browse](#browse) › **Project** to make a project, then drag a task onto it in the sidebar.

CLI: `bounty projects`, `bounty sections`, `bounty labels`, `bounty move 12 --project Work`, `bounty comment add 12 "..."`, `bounty attach add 12 receipt.pdf`.

## Setting things without typing
<!-- id=drag -->

**Drag a task** (with a mouse; on a phone hold it a moment, or swipe it left) and it turns into a ball while a **dock** of targets opens:

- finish, open, delete
- **points**: 1, 2, 3, 5, 8 … 50. Drop on one to set them, or hover a moment until it sticks and carry on to a day or the clock
- a priority, a project
- the next eight days, and an analog **clock**: the angle is the time, the inner ring AM, the outer ring PM. Hover a day for a moment and it sticks, then carry on to the clock to set day and time in one drag.
- the **Deadline / Plan for** switch picks which date you're setting
- **Give to**: a person, or anyone

You can also drop a task onto a project in the sidebar, a board column, a calendar day, or a day's heading on [Today](#today) and [Upcoming](#upcoming) (the week strip's days too). Dropped on today, a task whose time has passed moves to an hour from now.

**Changed your mind?** Every drop (a date, the clock, points, a priority, a project, a sub-task) and the selection bar's **Reschedule**, **Move** and **Priority** show **Undo** in the message (or press `z`). It puts the tasks back as they were. A due date moved later and straight back within 15 minutes doesn't count as postponed.

**Drag the +** (the sidebar's **Add task**, or the **+** in the phone's tab bar) instead of tapping it: the dock opens for a task that doesn't exist yet. Drop it on a day, the clock, a priority or a project and quick add opens with that already set.

**Drag a captured line** (an Inbox row that still needs points) onto a points value and it becomes a task. Hold on a value until it sticks, then drop it on a day or a project to file it there in one move. Dropped somewhere else first, Bounty asks for the points. **Discard** in the dock throws the line away.

**Right-click a task** (or press Shift+F10 on it) for its menu: **Finish**, **Open**, **Start 5 min**, a due date (Today, Tomorrow, Next week, **Pick…**), a priority, **More** or **Fewer** points, **Move to…**, **Give to…** and **Delete**. It's everything the dock does, without dragging. On the keyboard, `+` and `-` step the points of the focused task (or the selection), `>` and `<` move its due date a day.

**On every row** the flag and the points are cyclers: click to raise the priority or step the points up (1, 2, 3, 5, 8, 13, 20, 30, 50); right-click (shift-click, or flick down on a phone) to lower.

**On a phone**, Today shows a card the first time, **Tasks move under your finger**: swipe right to finish, swipe left or hold to pick a task up, tap or flick the points and the flag. **Got it** puts it away on that device.

**In the task pane** dates, times, points, penalty, priority, repeat, duration, project, section, labels and reminders are chips and a clock, each with an exact input for when you'd rather type. **Pick a date…** opens your device's calendar. **Finish** and **Start** sit at the top; the first step, cue, effort and dread are folded into **Make it easier to start** (open by itself when the task is overdue or has them).

> **Try it:** drag the **+** onto tomorrow in the dock, or drag an [Inbox](#inbox) line onto a points value.

> **Try it:** on [Today](#today), drag a task and drop it on tomorrow in the dock.

## Dates, reminders and repeats
<!-- id=reminders check=reminder -->

**Due vs planned.** The due time is the deadline; passing it can charge the penalty. The planned time is when you mean to do it, and costs nothing.

**Reminders.** Every task with a due time gets your **default reminder** (60 minutes before, unless you change it in [Settings › Notifications](#settings/notifications)). Add your own in the task pane under **Reminders**:

- **At a time**, once or again every 30 minutes, hour or day until it's done
- **Before it's due** (these move when the due time moves)
- **At a place**, arriving or leaving (Android only; your location stays on the phone)

Reminders have **Complete** and **Snooze** buttons on web push, Android and Mac.

**Repeats.** `daily`, `every:N`, `weekly:MO,WE,FR`, `monthly:15` (or the words in quick add). When one round is finished or missed, the next is made, with the same reminders.

> **Try it:** open a task with a due time and add a reminder 30 minutes before it.

CLI: `bounty remind add 12 --before 30m`, `bounty remind add 12 --at "tomorrow 9:00" --every 1h`.

## When a task slips
<!-- id=slips -->

Bounty is built to get you going again, not to punish you.

1. **A task goes overdue.** If it has a penalty you get one calm notice: "It happens. Re-plan it within 2 hours and there's no penalty." Overdue rows say `[late]`.
2. **Re-plan it** within the **rescue window** (2 hours by default). **Re-plan** offers a fresh start (this evening, tomorrow morning, the weekend, Monday, the 1st), the smallest next step, and a cue ("Tuesday after lunch"). No penalty.
3. **Past the window**, the penalty is charged once and the miss is recorded. Your accountability partner, if you have one, hears about it (not for `#private` tasks).

[Today](#today) also has **Move all to today** for overdue tasks. It doesn't ask "are you sure?": **Undo** in the message puts them back. Deleting an open, overdue task counts as a miss; deleting anything else is free.

**Tasks you keep moving later** (twice in two weeks) are **postponed**; your partner sees them, with one note the third time. A move you take straight back with **Undo** doesn't count.

**How hard should a slip land?** At the top of [Settings › Pressure and recovery](#settings/recovery), one tap: **Gentle** (no penalty figure in the notice, 12 hours to re-plan, a nudge after 2 days away), **Standard** (the defaults) or **Firm** (plain notices, no rescue window, no nudges). The fields below still fine-tune it.

CLI: `bounty replan 12 --to tomorrow --first-step "open the doc"`, `bounty failures`, `bounty postponed`, `bounty recovery preset gentle`.

## Getting started on hard things
<!-- id=start check=work -->

- **Five-minute start.** **Start** on a task runs a 5, 15 or 25 minute work session, with a timer bar under the header. Stopping early is fine. On Android the session also shows as a notification with a countdown and **Stop** / **Done** (on Android 16, a Live Update in the status bar), so you can leave the app and still see it.
- **Effort, dread, first step, cue.** Tell Bounty how long it takes (`~2h`), how much you dread it (`d4`), the smallest first step (`> open the doc`) and when you'll do it. The first step shows on the row and in reminders.
- **Slipping tasks.** A task snoozed or postponed three times, dreaded and untouched for a week, or a habit missed twice gets a card on Today: make it smaller, split it, start five minutes, or tell your partner.
- **I'm stuck.** Tells your partner, with no penalty and no change to the task. It sits in [Needs you](#needs) until you mark it resolved.
- **Welcome back.** After two days away, the app opens with "Welcome back." and two choices: five minutes on one thing, or a **fresh start** that moves everything overdue to tomorrow morning.
- **Plan the week.** On Sunday evening (and the 1st), [pick up to three things](#plan) and say when you'll do each.

The settings are in [Settings › Pressure and recovery](#settings/recovery).

> **Try it:** open a task and press **Start**. Five minutes is enough.

CLI: `bounty start 12`, `bounty stop`, `bounty stuck on 12`, `bounty week plan 12 15`.

## Habits, goals and days off
<!-- id=habits -->

- [Habits](#habits) shows each repeating task's current and best streak, "9 of the last 10", and a dot per round.
- **Goals** ([Settings › Goals and days off](#settings/goals)): tasks to finish per day or week, with a goal streak on Today, Habits and Insights, and optionally a notification when you reach it.
- **Days off** and **vacations** pause goal and habit streaks without breaking them. Penalties still apply.
- [Insights](#insights) charts what you finished, points earned and spent, on time vs late vs missed, and each project. Every chart has a table view.

CLI: `bounty streaks`, `bounty goals`, `bounty insights --days 30`.

## Filters, search, boards and calendars
<!-- id=filters check=filter -->

**Search** with `/` or Cmd/Ctrl+K: titles, notes and comments.

**Filters** pick tasks with a small language:

```
today | overdue
@Work & p1
#errand & next 7 days
!subtask & no date
points > 10
search: passport
```

`@project`, `@@project` (with its sub-projects), `#label`, `&`, `|`, `!` and parentheses; a comma gives several lists at once. Save one with a name, colour and favourite (favourites sit in the sidebar).

**Layouts.** Each project and saved filter is a **list**, a **board** (columns are sections, groups or priorities) or a **calendar** (month or week). On a board or calendar, `m` moves and `d` reschedules without dragging.

> **Try it:** [make a filter](#query) such as `today | overdue` and save it.

CLI: `bounty search passport`, `bounty filter run 'today | overdue'`.

## Many tasks at once
<!-- id=bulk -->

Select several (shift/cmd-click or `x`; on a phone, hold a task and let go) and a bar appears: complete, reschedule, move, prioritise, label or delete them together. Each goes through its normal path, so penalties and receipts behave as if you'd done them one by one.

CLI: `bounty bulk`.

## Spending points: pairing apps
<!-- id=apps check=app -->

1. In the app you want to pair, start pairing. It shows a 6-digit code.
2. In Bounty, open [Points › Apps](#points/apps), choose **Pair an app** and enter the **pairing code**.
3. The app now spends your points only, at its own prices.

Spends are always recorded, even below zero, because the use already happened. At 0 points or less, apps stop paid use until you earn more. Revoke an app any time.

**Temptation bundles** tie an app's treat to a task ("podcasts while I clean the kitchen"): it's free while a work session on that task runs. Add one in the task pane.

CLI: `bounty apps approve 123456`, `bounty apps revoke 2`, `bounty bundle add 12 --app Narrate --item podcasts`.

## The allowance
<!-- id=allowance -->

Off by default. Turn it on in [Settings › Pressure and recovery](#settings/recovery).

With it on, your apps get **minutes a day** instead of running on points alone: about 120 when things are calm, down to a floor of 20 as deadlines close in, worked out from how much work is due by each deadline against your focus time. It never drops within a day, and drops at most a quarter from one day to the next. Work sessions give up to 30 minutes back.

Past the allowance, points buy more time (at a price that rises with pressure), and debt no longer locks apps. The **Allowance** screen says why it is what it is. A **hard week** gives the full allowance for up to 14 days in any 30; penalties still apply.

CLI: `bounty recovery set allowanceMode on`, `bounty allowance explain`, `bounty pause --days 7`.

## Your partner, contacts and offers
<!-- id=people check=contact -->

All of these are in [Settings › People](#settings/members).

**An accountability partner** is someone you trust who hears about every task you miss. Name them; they accept, and can step down later. That's all they get: a **Partner** page with your misses and postponements. No approvals, no edits, no access to your lists or points. Label a task `#private` to keep its misses to yourself.

**Contacts** are members you allow to offer you tasks. It's one-way: adding Sam lets Sam offer to you. Your partner always can.

**Offers** appear in [Needs you](#needs). **Accept** one (you can change its points, penalty or due time first) and it joins your list; **Decline** it with a note. Nothing touches your list or points until you accept. When you finish a task someone gave you, they get a **receipt**: good news only.

**Invite links** let someone without an account offer you tasks. Link offers can't carry a penalty.

**Blocks** end every tie with a member: partner, contacts, shared projects, pending offers. They aren't told.

> **Try it:** in [Settings › People](#settings/members), add someone as a contact.

CLI: `bounty partner set pat`, `bounty contacts add sam`, `bounty offers ls`, `bounty invites add Sam`, `bounty blocks add sam`.

## Giving tasks away
<!-- id=give check=give -->

Any open task of yours can go to someone else, or to anyone:

- **While making it:** **For** in quick add (Me, Anyone, or each person who added you), or `+Sam` / `+anyone` in the line.
- **By dragging:** the dock's **Give to** row, under the clock.
- **From the task pane:** **Give to…**, and **Take back** while nobody has taken it.
- **From Assist:** each proposed task has a For menu.

Giving to a member sends them an **offer**; giving to anyone puts it on the [Board](#board) for one person to claim. **The task stays yours until they accept or claim it**, then it leaves your list. Finishing or deleting it first takes the offer back.

> **Try it:** [open quick add](#capture), type a task with `+anyone`, and see it on the [Board](#board).

CLI: `bounty give 12 sam`, `bounty give 12 anyone`.

## Doing things together
<!-- id=together check=shared -->

**Shared projects.** A project's **Share** button lets other members put their own tasks in it and see everyone's (never `#private` ones). Each task stays its member's, with their own points; nobody edits anyone else's. Members can offer each other tasks in it without being contacts, and **New task for the team** puts one up for grabs there.

**The bounty board.** On the [Board](#board), **Post a bounty** for anyone who added you (or a shared project's members). Whoever claims it gets it on their list, and can change its points or due time as with an offer.

- **How many claims:** one (the default), a number, or no limit
- **Each person may claim it:** once, or again after finishing the last one
- The Board says whether you can claim each post, and why not

**Focus together.** Start a work session **together** and the people you're connected to see that you're focusing and for how long, never on what. They **Join** with a task of their own, ending at the same time. See [Focus together](#focus).

**Share a template** to give a member their own copy of one of yours.

CLI: `bounty share add House sam`, `bounty board post "Wash the car" -p 30 --slots 3`, `bounty board claim 4`, `bounty start 12 --together --invite sam`, `bounty templates share "Weekly reset" --to sam`.

## AI help
<!-- id=ai -->

Off until someone adds a Claude API key in [Settings › AI](#settings/ai). While it's off, Bounty never contacts Anthropic and no AI buttons appear.

- **Assist:** type or say everything on your mind ("renew my passport before March, call mom on Sunday, gym three times a week") and press **Assist** in quick add. Claude proposes one quick-add line per task, with points on your own scale and planned dates spread over your lighter days. You tick the ones to keep.
- **Voice, with Assist:** say a long ramble and it goes to Assist by itself once you stop.
- **Ask AI:** in search, type "overdue work tasks" and choose **Ask AI**.
- **First step:** a suggested smallest next step for a task.

Before every call you see exactly what will be sent: only the text you typed, the date and time, your timezone, and your project and label names. Never your tasks, notes, points or history.

CLI: `bounty ai status`, `bounty ai assist "..." --preview`.

## Notifications everywhere
<!-- id=notify check=notify -->

Set these up in [Settings › Notifications](#settings/notifications):

- **This browser:** "Enable notifications on this device" (needs HTTPS or localhost).
- **ntfy:** your own topic, then subscribe in the ntfy app.
- **Android app:** checks every 15 minutes, with Complete / Snooze buttons, and fires place reminders. Its **Today** home-screen widget (touch and hold the home screen › Widgets › Bounty) shows your balance and up to four tasks that are overdue or due today: tap a circle to finish one, a title to open it, **+** to capture.
- **Mac app:** checks every minute while it runs. The menu bar shows your balance, the counts, the daily goal and a checklist of what's overdue or due today: click a circle to finish a task, click its title to open it. ⌃⌥B captures from any app.

> **Try it:** turn on notifications for this device, then send a test.

CLI: `bounty notify test`.

## Your data
<!-- id=data -->

In [Settings › Data](#settings/data) and [Settings › Calendar](#settings/calendar):

- **Export** everything as JSON, or your tasks as CSV.
- **Import** a Todoist project's CSV ("Export as a template" in Todoist) or a Bounty JSON export. There's a dry run, importing the same file twice adds nothing, and imports never touch your points.
- **Templates:** on a project, **Save as template** keeps its open tasks with due times as offsets; **Apply template** makes them again, relative to now.
- **Backups:** the server keeps one a day (the newest 14). You can get your own open tasks back from a day's backup.
- **Calendar feed:** a link your calendar app subscribes to, showing each open task with a due time: just "Busy", titles, or everything.

CLI: `bounty export -o bounty.json`, `bounty import Home.csv --points 5 --dry-run`, `bounty calendar add --privacy title`.

## Your account
<!-- id=account -->

In [Settings › Account](#settings/account):

- Change your name and password; see where you're signed in and sign out anywhere. A sign-in unused for 90 days ends by itself.
- **Add another account** to share one browser or app between people, then switch.
- **Close** your account (the admin can reopen it) or, if it has no data, delete it.
- Your **Timezone**: tap **Use this device's** rather than typing it.
- [Appearance](#settings/appearance) picks light, dark or the system's choice.

These settings, and the ones in Notifications and Pressure and recovery, save themselves as you change them (a box when you leave it or press Enter). There's no Save button to forget.

Forgot your password? Ask the admin for a one-time reset link.

CLI: `bounty account show`, `bounty password change`, `bounty sessions ls`.

## For the admin
<!-- id=admin -->

The admin is an ordinary member who also looks after the server, in [Settings › People](#settings/members):

- **Joining:** who may sign up: anyone (the default), only people with a join link, or nobody.
- **Members:** add, close, reopen or delete accounts; make a **reset link** for someone who forgot their password; **hand over** the admin role before leaving.
- **Member list:** show everyone, or only the people each member is connected to.
- **Server settings:** the public URL, the ntfy server, the attachment size limit, the AI key.
- **Locked out yourself?** On the server: `bounty recover NAME --data ~/.bounty`.

## Keys and accessibility
<!-- id=keys -->

Press `?` for every shortcut. The essentials:

| Key | Does |
|---|---|
| `q` / `c` | quick add |
| `/`, Cmd/Ctrl+K | search and commands |
| `g t`, `g u`, `g n`, `g g` | Today, Upcoming, Needs you, this Guide |
| `j` / `k` | next / previous task |
| `e`, Enter | open it |
| `x` | select it |
| `m` / `d` | move / reschedule it |
| `1`–`4` | priority |
| `z` | undo the last finish |
| Esc | close whatever is open |

Everything works with a keyboard and a screen reader, and status is never shown by colour alone. The `?` dialog can turn single-key shortcuts off for voice control.

Every screen also has a command: add `--json` to any `bounty` command for one JSON document on stdout. `bounty guide` reads this guide in the terminal.

## What's new
<!-- id=whats-new -->

- **2026-12-22: Faster.** Finishing, moving and editing tasks shows at once, other devices follow within a second or so, and the app opens with your lists as you left them, also offline. `bounty sync` for scripts. [See how](#guide/around).
- **2026-12-21: Less typing.** A microphone in quick add without AI (Android too), a right-click menu on tasks, paste a list to add one task per line, Gentle / Standard / Firm for slips, points in the drag dock, and captured lines you drag onto them; drag the **+** to where a task goes; drop tasks on the days of Today and Upcoming; quick add starts in the project you're looking at, suggests points "like last time" and warns when a due time has already passed; settings that save themselves; a Capture tile in Android's Quick Settings, a Today widget and the work-session timer as a notification; **Add to Bounty** in the Mac's Services menu and a Today checklist in its menu bar; **Undo** after a drag, a move or a new date; a tidier task pane. [See how](#guide/drag).
- **2026-12-20: The guide.** This walk-through, in the app: Guide in the sidebar (or Browse), a card on Today for new members, parts that tick themselves off, and this list. `bounty guide`. [Start here](#guide/idea).
- **2026-12-20: Give tasks as you make them.** **For** in quick add and `+Sam` / `+anyone`, the dock's **Give to** row, **Give to…** / **Take back** in the task pane, a For menu in Assist. Board posts can take several claims. [See how](#guide/give).
- **2026-12-19: Accounts.** Passwords, sign-ins, closing accounts, partner consent and blocks. [See how](#guide/account).
