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

## Module boundaries

- `supervision/`, `engine/`, `watcher/` and `skill/` contain domain behavior and
  must not import the HTTP entrypoint or presentation helpers.
- `api/` contains pure HTTP projections and renderers, never arbitration.
- `server.py` wires dependencies and routes; it must not become a second domain
  layer.
- Protocol payloads are converted to typed boundary objects before entering the
  core. Persistent state transitions are validated centrally.

The architecture tests enforce these boundaries and conservative size budgets.
