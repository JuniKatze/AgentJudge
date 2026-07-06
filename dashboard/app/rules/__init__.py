"""Rule lifecycle management — builtin baseline, active (approved), and the
self-learning review queue (pending), per implementation spec §3 / §5.

The RulesEngine (app/engine/rules.py) only *matches*; this package *governs* the
rule set: enqueuing watcher-suggested candidates, and an admin approve/reject
flow that promotes a candidate into active.json (which the engine then reloads).
"""

from .store import RulesStore

__all__ = ["RulesStore"]
