# Backend design

AgentJudge has one primary job: prevent an assistant agent from executing an
unsafe tool call. Availability, auditability and operator convenience support
that job; they do not weaken it.

## Trust boundaries

- Pointer is the execution boundary. It alone blocks or releases the tool call
  and owns the terminal deadline.
- Deterministic guards run before probabilistic reasoning. A definitive deny is
  never relaxed by Watcher or policy.
- Watcher produces evidence and an `allow | deny` verdict. Policy is the only
  component allowed to tighten that verdict into the final decision.
- A final allow is valid only after its audit record commits. Any missing,
  malformed, timed-out or unavailable safety dependency fails closed.
- Human review is post-hoc. It never creates a third runtime action or extends
  an intercepted call's deadline.

## One call, one lifecycle

The runtime action set is `allow | deny`. The durable lifecycle is:

`received -> evaluating -> decided -> closed | failed`

`decided` means Backend has an authoritative decision but delivery is not yet
confirmed. Delivery acknowledgement is data (`delivery_status`), not another
state. Terminal states cannot be reopened.

Pointer supplies an absolute terminal deadline. Backend conservatively combines
it with a 60-second local cap, reserves delivery time once, then passes the same
remaining budget through queueing, Watcher, model calls and investigation tools.
Timeout always means deny plus critical review.

## Configuration

Operators configure capabilities and real safety trade-offs, not internal
implementation stages. Policy exposes only:

- highest severity eligible for automatic allow;
- minimum confidence eligible for automatic allow.

Review priority is derived from evidence. Watcher concurrency is a capacity
setting. Deadline, delivery reserve, failure priority and internal phase timing
are system invariants rather than independently tunable knobs.

Configuration writes use optimistic concurrency. The browser submits the
version it read; a stale editor receives a conflict instead of overwriting a
newer change. Secret material and public configuration commit in one database
transaction, while API projections return only credential metadata or masks.
Model identities are qualified as `provider_id::model_id`; a bare model name is
accepted only when it is unambiguous across enabled providers.

Session continuity is context, never authorization. A prior allow may be shown
to Watcher as evidence but cannot bypass deterministic checks or independently
produce another allow.

## Read models and audit evidence

The event ledger is the operator-facing projection of approval lifecycle,
terminal audit facts, model observations and human review history. Those sources
are read inside one PostgreSQL repeatable-read transaction. Terminal audit facts
replace in-flight projections for the same tool call. Its opaque keyset cursor
orders indexed database timestamps plus stable source identifiers; the first
page fixes a snapshot boundary which every older page retains. Exact available
counts, truncation and continuation are explicit, so the browser never invents
totals or reconciles competing copies.

The database HMAC chain detects row mutation and internal truncation against its
stored tip. An independently configured external anchor is required to detect
whole-database deletion or coordinated replacement; system self-check reports
its absence rather than claiming stronger integrity than is available.

## Operational truth

`/health/live` reports process liveness. `/health/ready` additionally verifies
the database and reports whether this replica owns the Pointer supervision
runtime. One replica is active; other replicas stay alive as non-ready standby
nodes, reject supervision writes, and continuously contend for safe takeover.
Before takeover they reload configuration, credentials, hosts and rules from
PostgreSQL. Container health checks use readiness. The dashboard reports WebSocket
connectivity, observed Pointer protocol versions and Watcher diagnostics as
separate facts; none of these alone is labelled “system healthy.”

## Module boundaries

- `supervision/`, `engine/`, `watcher/` and `skill/` contain domain behavior and
  must not import the HTTP entrypoint or presentation helpers.
- `api/` contains independently reviewable HTTP boundaries for authentication,
  audit/read models, rules governance, skills, runtime diagnostics, hosts,
  settings and model providers. It may orchestrate a use case but never performs
  arbitration.
- `server.py` owns dependency construction, lifecycle, middleware, operational
  probes, the viewer transport and static delivery. API route behavior belongs
  to an `api/` boundary, so the entrypoint cannot become a second domain layer.
- Protocol payloads are converted to typed boundary objects before entering the
  core. Persistent state transitions are validated centrally.

The architecture tests enforce these boundaries and conservative size budgets.
