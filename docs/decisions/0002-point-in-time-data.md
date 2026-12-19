# ADR 0002: Make Point-in-Time Availability Explicit

- **Status:** Accepted
- **Date:** 2026-08-04

## Context

Trading research can appear profitable when it accidentally uses information unavailable at the
decision time. Economic effective dates, publication times, provider receipt, local ingestion, and
later revisions are different facts. Fundamentals, earnings calendars, filings, estimates,
corporate actions, symbols, and universes all change or are revised.

## Decision

All research-relevant observations carry explicit provenance and sufficient timestamps to answer
what was knowable at a historical decision time.

- Distinguish event, publication, provider receipt, feed availability, ingestion, economic
  effectiveness, revision, recording, and decision times.
- Store timezone-aware UTC values while retaining material original timezone/text.
- If availability is unknown, use local ingestion time and mark it as inferred; never backdate it.
- Preserve revisions/restatements as new linked versions rather than overwriting history.
- Preserve conflicting provider observations and explicit resolution status.
- Use effective-dated instrument aliases, universe membership, and corporate actions.
- Classify sessions through versioned exchange calendars.
- Historical selection requires availability and revision times no later than the decision time.

## Consequences

Positive:

- Backtests and shadow comparisons can be audited for look-ahead leakage.
- Data conflicts and revisions remain visible.
- Live and historical pipelines share the same semantics.

Costs:

- More metadata, storage, and validation are required.
- Some cheap providers may be unusable when historical availability cannot be established.
- Data-quality uncertainty will cause abstention rather than complete-looking output.

## Rejected alternatives

- **Keep only the latest value:** leaks revisions into history and destroys auditability.
- **Use economic period end as availability:** confuses validity with publication.
- **Assume provider timestamps are correct:** hides clock, latency, and provenance problems.
