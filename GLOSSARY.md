# Glossary

**Owner**
: The person who earns and spends points. Each Bounty has exactly one owner.

**Partner** (accountability partner)
: An optional second person who reviews what the owner checks off. Only the partner approves, rejects or adjusts while one exists.

**Task**
: Something to do, with a **bounty**: the points it pays.
: Status runs `open` → `done` (paid, awaiting review) → `approved` or `rejected`. `archived` hides a task that has ledger history.

**Inbox**
: Lines the owner captured without points. An item is `open`, then `filed` (a normal task now exists) or `discarded`. It is not a task: it never penalizes or touches the ledger. API: `/api/capture`.

**One-line capture**
: Typing a task as one line (`quick.py`). Points make it a task at once; otherwise it waits in the inbox.

**Streak**
: For a repeating task, the run of on-time occurrences ending at the newest settled one. Each settled occurrence is a `hit` (on time), `late` (done after its penalty was charged), `miss` (charged, never done) or `rejected`; late, miss and rejected end the streak. "9 of the last 10" counts hits among the newest ten. Worked out from the tasks (`series`), not stored. API: `/api/streaks`.

**Change request**
: With a partner, an owner's edit that eases a penalty (lower penalty, later or cleared due time, changed or removed repeat, delete) waits as a request: `pending` → `approved`, `denied`, `cancelled`, or `expired` (the penalty was charged first). The rest of the edit applies at once. The first 10 minutes of a task you made yourself are exempt.

**Offer**
: A task someone proposes to the owner. Status runs `pending` → `accepted` (a normal open task now exists), `declined` or `withdrawn`.
: The partner offers from their account and is the only one who can attach a penalty. Anyone else uses an **invite link** and can't.
: The owner may change the points or due time when accepting.

**Invite link**
: A `bty_inv_…` token in a URL (`/offer.html#…`) that lets someone without an account send offers. It reaches nothing else, and the owner can revoke it.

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
: - `adjust`: a partner's bonus or fine

**Balance**
: The sum of the ledger. It can be negative (**debt**).

**canSpend**
: balance > 0. When it's false, every paired app must stop paid usage. This is the **hard gate**.

**Pending**
: Points paid for tasks still awaiting review. They are already included in the balance, and a rejection takes them back.

**App**
: A program paired with Bounty that spends points. It owns its prices and items. Bounty only records `{points, item}`.

**Pairing**
: The app shows a 6-digit **code**, and the owner approves it. The app then claims its **app token** (`bty_app_…`) once.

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
