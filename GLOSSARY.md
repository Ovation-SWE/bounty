# Glossary

**Owner**
: The person who earns and spends points. Each Bounty has exactly one owner.

**Partner** (accountability partner)
: An optional second person who reviews what the owner checks off. Only the partner approves, rejects or adjusts while one exists.

**Task**
: Something to do, with a **bounty**: the points it pays.
: Status runs `open` → `done` (paid, awaiting review) → `approved` or `rejected`. `archived` hides a task that has ledger history.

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
