"""bounty-sdk: let an app spend the user's Bounty points.

    from bounty_sdk import Bounty, Meter, FileStore

    bounty = Bounty("http://nas:8777", token, store=FileStore("~/.myapp/bounty.json"), device="mac")
    if not bounty.can_spend():
        tell_user("Out of Bounty points. Finish a task to earn more.")

    meter = Meter(bounty, minutes_per_point=3, item="listening", on_exhausted=pause_playback)
    meter.tick(5.0)      # report 5 s of real use (or meter.start() / meter.update() / meter.stop())
    meter.stop()         # flushes what's owed

Allowance first (when the member has turned the allowance on):
    g = bounty.gate()            # {"allow", "reason", "paid"}; paid: points buy time past the allowance
    bounty.report_usage(60, "listening")   # every minute of real use, always accepted

Pairing (once):
    p = Bounty("http://nas:8777").pair("My App")
    show(p.code)                 # the user approves it in Bounty
    token = p.wait()             # save it with your app's secrets

See sdk/openapi.yaml for the HTTP contract.
"""

from .client import Allowance, Bounty, BountyError, NotPaired, Pairing, Wallet
from .meter import Meter
from .stores import FileStore, MemoryStore, Store

__all__ = ["Allowance", "Bounty", "BountyError", "NotPaired", "Pairing", "Wallet", "Meter", "FileStore", "MemoryStore", "Store"]
