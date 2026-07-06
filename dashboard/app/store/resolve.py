"""Resolve a host's effective config = global default overlaid with the host's
sparse override. Pure + dependency-free so it is trivially unit-testable.

Only the threshold-style sections (watcher/policy/dlp) are merged here. Rule
list semantics (disabled/added) live with the RulesEngine call site, not here.
"""

_SECTIONS = ("watcher", "policy", "dlp")


def resolve_effective(global_cfg: dict, override: dict | None) -> dict:
    override = override or {}
    out: dict = {}
    for seg in _SECTIONS:
        base = dict(global_cfg.get(seg, {}))
        ov = override.get(seg) if isinstance(override.get(seg), dict) else {}
        base.update(ov)
        out[seg] = base
    return out
