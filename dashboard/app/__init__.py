"""Pointer Dashboard application package.

Organised by responsibility into sub-packages:

  engine/      — decision pipeline
    history.py    SessionHistory: per-session tool-call history with decay
    prompts.py    watcher system prompt + prompt building + JSON extraction
    watcher.py    Watcher: LLM client management + tool-call evaluation
    rules.py      RulesEngine: deterministic regex pre-filter (P1)
    policy.py     Policy: threshold arbitration, tighten-not-loosen (P2)
    pipeline.py   ApprovalPipeline: approval orchestration (logic)

  rules/       — rule lifecycle (P4)
    store.py      RulesStore: builtin/active/pending + review queue approve/reject

  audit/       — durable decision log (P3)
    store.py      AuditStore: SQLite sessions + tool_calls + statistics

  transport/   — wire I/O
    hub.py        ViewerHub: browser-viewer set + broadcast
    cluster.py    ClusterManager: per-host Gateway connections

  store/       — persistence
    config.py     ConfigStore: dashboard config + policy persistence + masking
    hosts.py      HostRegistry: registered-host CRUD + persistence

  http_api.py  — aiohttp routes and handlers

Runtime state (config.json, hosts.json, .env, audit.db, rules/{active,pending}.json)
lives under ../data/. Wiring lives in ../server.py.
"""
