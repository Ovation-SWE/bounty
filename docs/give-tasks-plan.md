# Giving tasks to people: plan

Today, sending someone a task means a separate "Offer a task" dialog (palette, Needs view) with its own form, and
the bounty board has another one (`team.js` `newTeamTask`). Neither knows the task you already wrote down, and AI
can't help. This plan folds "who is it for" into the places where tasks are made and moved.

## What changes for the member

1. **Quick add has a "For" button**, next to Due, Points, Project… Its panel is a row of chips: *Me* (the default),
   *Anyone* (the bounty board: the first to claim it gets it), then each person who lets you offer them tasks. The
   line understands it too: `fix the sink tomorrow 15p +Sam` gives it to Sam, `+anyone` puts it up for grabs. A pill
   shows "→ Sam", the help line says what will happen ("Sam gets it if they accept"), and Add becomes
   "Offer to Sam" / "Put up for grabs". Fields an offer can't carry (repeat, planned, priority, effort) are named in
   the help line and left out. An offer needs points (what they'd earn).
2. **Drag a task onto a person.** The drag dock gets a "Give to" row right under the clock: *Anyone* plus a pad per
   person. Dropping sends an offer (or a board post) made from the task. The task stays on your list, marked
   "Offered to Sam" / "Up for grabs", until it's accepted or claimed: then it leaves your list. If they decline, or
   you withdraw, it simply stays yours. Several selected tasks can be given at once.
3. **AI Assist knows your people.** "ask Sam to fix the sink by friday, and someone should pick up the cake" becomes
   `Fix the sink 2027-01-01 15p +Sam` and `Pick up the cake 10p +anyone`. Each proposal shows who it's for, with a
   picker to change it (Me / Anyone / a person). Adding sends offers and posts for those, and the rest go through
   capture as before.
4. **"Offer a task" opens quick add with For set**, so there is one place to make a task, for anyone.

## Rules (unchanged, restated)

- Offers still need permission (`members.may_offer`, or a shared project both are in). The dock and the For chips
  list only people you may offer to; the server still checks.
- Nothing reaches anyone's list or ledger until they accept or claim.
- A repeating task can't be given (an offer is one task); the server says so.
- Until it is accepted, a given task is still yours: due, penalty and reminders work as before.

## Server

- Migration `_give`: `offers.source_task_id` and `posts.source_task_id` (`REFERENCES tasks(id) ON DELETE SET NULL`),
  indexed.
- `give.py`: `POST /api/tasks/{id}/give` `{to: id | name | "anyone", penalty?, idem_key?}`. Reads the task (yours,
  open, not repeating, not already given), and makes an offer (`offers._create`) or a post (`board.create`) from its
  title, notes, points, penalty, tags, due and project (a shared project's id when both are in it). Records
  activity "given".
- On accept (`offers.accept`) or claim (`board.claim`) of a given task: if the source task is no longer open (you
  finished or deleted it), the offer/post is withdrawn and the answer is 409 "already done". Otherwise the source
  task leaves your list (`tasks.delete`: archived if it has ledger history) with activity "handed over".
- `GET /api/tasks` rows carry `givenTo`: the pending offer's recipient name, `"anyone"` for an open post, else null.
- `quick.py`: `+Name` / `+anyone` → `to` (`+30m` etc. stay relative times). `/api/parse` resolves it to
  `toId` / `toName`, or `toError` when that person can't be offered tasks.
- `ai.py`: Assist's context lists who the member may give tasks to (names only) and the prompt explains `+Name`
  and `+anyone`. `read_proposals` marks each proposal `becomes: "offer" | "post"` when it has `to`.
- CLI: `bounty give <id> --to NAME|anyone [--penalty N]` (`tests/test_cli_parity.py`).

## Web app

- `lib/people.js`: the people you may offer to (`/api/members`, `canOffer`), cached for the dock.
- `quickAdd.js`: the For tool and pill; submitting with `to` posts `/api/offers` or `/api/board`. `openOffer(to)`
  opens quick add with For set; the old offer dialog goes.
- `dock.js` / `dnd.js`: the "Give to" row and its drop (`give:<id|anyone>`).
- `taskRow.js` / `detail.js`: the "Offered to Sam" / "Up for grabs" mark.
- `assist.js`: the For picker per proposal; offers and posts for given lines.

## Tests

- `test_give.py`: give → accept removes the source; decline/withdraw keeps it; board give → claim; finished source
  refuses the accept; repeating and double gives refused; permission still checked; `givenTo` on the list.
- `test_quick.py`: `+Sam`, `+anyone`, `+30m` unchanged. `/api/parse` resolves names.
- `test_ai.py`: Assist context lists people; proposals with `+Name` become offers.
- CLI: `bounty give`.

## Bounties for more than one claim

A board post can take several claims, or the same person more than once.

- `posts.slots`: how many claims in all (1 by default; 0 means no limit). `posts.per_person`: how many times one
  member may claim it (1 by default; 0 means no limit). Every claim is a row in `post_claims` (post, member, the
  task it made); the old single `claimed_by` still names the last claimer for older readers.
- A post stays `open` until its slots are full, then it's `claimed`. A member may claim again only after they
  finished (or lost) the task from their last claim, and only up to `per_person`.
- The board says, per viewer, `canClaim`, `myClaims` and `why` not; the summary's board count counts only posts
  you can claim now.
- A task given to "anyone" (give.py) is always a single claim: the poster's own task can only be handed over once.
- Web: "Who can claim it" in the "Post a bounty" / "Task for the team" dialog (one person, several people, anyone
  any number of times); post rows show "2 of 5 claimed", who claimed it, and "Claim again". CLI:
  `bounty board post --slots N --per-person N`.
