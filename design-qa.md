# Frontend design QA — 2026-08-09

## Scope and evidence

- Visual reference: `.design-references/frontend-audit-2026-08-09/13-direction-corrected-ledger.png`
- Final implementation captures: `.design-references/frontend-implementation-2026-08-09/13-event-ledger-final.png` through `19-skill-governance-final.png`
- Same-frame comparisons: `20-reference-implementation-comparison.png`, `21-inspector-comparison.png`, and `22-pending-state-comparison.png`
- Viewports checked: 1440×1024, 1100×900, and 768×900
- Interactive states checked: navigation, ledger tabs and filters, event selection, inspector open/close, pending review action, review dialog, sync popover, empty session audit, empty Skill governance, and system subpages

The reference establishes the information architecture and density target. Backend event, review, rule, session, permission, and diagnostics contracts remain authoritative where the mock differs from the running system.

## Findings resolved

### P1 — event filters overflowed at narrower desktop widths

- Evidence: the first 1100 px implementation capture pushed filter controls outside their surface.
- Impact: filters became partially inaccessible before the navigation collapsed.
- Fix: changed the filter surface to a responsive two/four-column grid, kept keyword and actions on explicit spans, and preserved table horizontal scrolling independently.
- Result: 1100 px and 768 px captures have no control overlap or clipping.

### P1 — automatic decisions and human review states were semantically mixed

- Evidence: the old page and early mock vocabulary allowed labels such as “已阻断” to appear as review states.
- Impact: users could not distinguish an already executed safety decision from a later audit conclusion.
- Fix: the ledger now has separate “自动裁决” and “复核状态” fields. Automatic states are 放行/阻断/研判中/观察; review states are 待复核/已复核/无需复核/—.
- Result: tabs, filters, table badges, inspector, and review dialog use one consistent state model.

### P1 — review completion removed the only discoverable record

- Evidence: the previous queue-focused page made resolved items disappear and forced users to search elsewhere.
- Impact: audit continuity was broken after review.
- Fix: pending and resolved reviews are queried as one history, merged into the event ledger, and retained after a review is recorded. Session audit remains the drill-down for full conversation context.
- Result: one ledger supports all/pending/resolved views without duplicating an “event stream” and “review queue.”

### P1 — isolated Watcher validation page presented missing activity as failure

- Evidence: the old page regularly opened with a load-failed state and had no clear operator task.
- Impact: absence of recent Watcher calls looked like a broken safety subsystem.
- Fix: folded Watcher diagnostics, recent invocation state, realtime connection health, and system self-check into “运行状态”; empty diagnostics now explain that no invocation is not a failure.
- Result: the system section exposes actionable health information without a redundant validation destination.

### P2 — inspector information density was below the approved direction

- Evidence: the initial implementation omitted visible provenance and policy configuration details present in the reference.
- Impact: operators had to infer why a decision happened.
- Fix: added a structured automatic decision chain plus decision reason, confidence, source, policy configuration, processing time, review priority, session reliability, Pointer acknowledgement, review history, and related-record links. Fields are rendered only from real event/review contracts.
- Result: the inspector remains scan-friendly while covering the backend evidence available for each event.

### P2 — stale navigation and compatibility wording contradicted the current product model

- Evidence: legacy routes and labels still described approval queues, settings versions, and “人工介入(兼容).”
- Impact: product structure reflected implementation history rather than operator tasks.
- Fix: consolidated tracking around “事件台账 / 会话审计,” made trial run secondary to rules, split system configuration into protection/notifications/users/status, and retained redirects for old URLs.
- Result: primary navigation is task-based; historical URLs remain safe.

### P2 — supporting pages did not share a consistent hierarchy

- Evidence: system settings were crowded into one page and some empty states used stale or generic wording.
- Impact: pages felt unrelated despite sharing one shell.
- Fix: reused the existing typography, spacing, border, icon, field, table, and empty-state patterns across every route; rewrote titles and empty copy to match current backend responsibilities.
- Result: all captured pages retain the established AgentJudge visual language.

## Accessibility and resilience check

- Semantic buttons, links, form labels, select controls, dialog actions, and table structure are retained.
- Keyboard focus uses the existing visible focus tokens; disabled pagination and resolving actions expose disabled state.
- Status meaning does not rely on color alone: every color badge includes text.
- Text wraps in inspector detail values; command cells truncate within a horizontally scrollable table.
- Navigation collapses before the content becomes unusable; no P0/P1/P2 responsive issue remains in the checked viewports.
- No fake imagery, handcrafted SVG, decorative CSS art, or placeholder asset was introduced.

## Verification

- Frontend lint: passed
- Frontend unit tests: 3 passed
- Frontend production build: passed under the repository's fnm-managed Node 22 target
- Backend full suite: 615 passed; two upstream `ldap3`/`pyasn1` deprecation warnings only
- Static security evaluation: 0/12 false positives and 0/16 static false negatives
- Pointer adapter: 3 test suites passed under the fnm-managed Node 22 target
- Browser smoke test: authenticated navigation across all 11 primary routes,
  review dialog keyboard flow, desktop/mobile layouts, and failed-response
  monitoring completed without console or HTTP errors
- `git diff --check`: passed

final result: passed
