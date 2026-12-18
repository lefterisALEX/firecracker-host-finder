"""Shared state between the poller loop and the web UI.

Only the row list / primary reference / timestamp are exposed to HTTP. The full
config (which holds secrets) is kept here too but is never serialized.
"""

STATE = {
    "rows": [],          # current table rows (candidates + reference rows)
    "primary": None,     # primary reference dict
    "updated": None,     # ISO timestamp of the last refresh
    "cfg": None,         # full config (NOT served)
    "ai": {},            # on-demand AI scores, keyed by "source:id"
}
