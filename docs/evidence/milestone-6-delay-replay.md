# Milestone 6 Saved-Event Delay Replay Evidence

**Requirement:** `REQ-VALIDATION-001`  
**Boundary:** local, fictitious, deterministic, and trading-disabled

## Implemented result

The slice reports delay-specific eligible reference observations at exactly 1, 5, 15, 30, and 60
seconds after a saved fictitious event. A manifest explicitly binds event and replay as-of values,
all five independent knowledge cutoffs, experiment/event identity, data snapshot and data version,
configuration version, code version, cost-assumption version, exact delays, and the disabled trading
state. Canonical JSON produces reproducible SHA-256 manifest and result digests.

Each delay retains a complete immutable revision lineage. Only the terminal revision visible under
every cutoff and the replay as-of can qualify, and it must be explicitly `AVAILABLE` with a finite,
positive `Decimal` reference with its complete predecessor chain visible. A non-original revision
with any query-invisible predecessor receives `missing_visible_predecessor`. Every late cutoff,
post-replay reference, unknown, unavailable, conflicted, incomplete, or superseded revision remains
in the report with a typed exclusion. A later visible correction may be selected by a later replay
but cannot mutate the earlier frozen result or its digest. Public partial-history selection walks
named predecessor identities through the complete chain and fails closed when any link is absent or
query-invisible. Visible branches, duplicate children, cycles, multiple originals, and other
non-linear topologies retain an explicit `revision_topology_conflict` on every affected visible
revision before terminal selection. That includes a mixed visible history containing an original,
a disconnected correction, and another correction naming the original: no member of that lineage
can become eligible or costed, while the disconnected correction also retains its explicit
`missing_visible_predecessor` reason. Each result offset binds the exact authoritative manifest
object and its complete structural content plus the complete history in an immutable selection
context; eligibility, reference, and cost accessors revalidate that binding before returning. The
containing result uses validating public manifest, reference-set, and offset properties bound to
the exact original object identities and complete structural content. A separate manifest audit
seal includes snapshot `created_at` without adding that audit timestamp to canonical experiment
identity. Public offset, eligible-reference, cost, and canonicalization access therefore fails
closed after nested manifest mutation, coordinated replacement with another valid result, or
in-place history rewrite. Result-owned contexts, decisions, and offsets share a private frozen,
slotted parent integrity guard that captures original nested graph and tuple identities without
recursive child validation. Retained aliases therefore fail closed after any authoritative parent
graph mutation, while standalone direct domain construction retains its local validation behavior.
The decision's public cost property validates the gate before exposing its privately retained
estimate.

Eligible references receive a deterministic versioned one-side cost estimate under a local
precision-28, `ROUND_HALF_EVEN` decimal context. The report does not create a fill, round trip,
P&L, position, portfolio result, performance measure, profitability conclusion, recommendation,
order, broker action, or execution state.

## Synthetic evidence

`tests/fixtures/milestone6/fictitious-delay-replay.json` is explicitly fictitious and contains no
real issuer, security, price, provider response, account state, or outcome. It supplies only stable
contract values for repeatable tests.

Focused tests cover:

- the exact required delay tuple and deterministic output order;
- explicit event/replay as-of binding and all five independently late cutoff paths;
- frozen/slotted contracts, complete linear predecessor chains, unique revisions, and causal times;
- recursive fail-closed revalidation of nested timestamps, identities, provenance, revisions,
  snapshots, versions, and cost assumptions after hostile mutation;
- direct partial-history selection for absent and query-invisible predecessors across multi-revision
  chains;
- mixed visible original, disconnected correction, and later correction history that fails closed
  before terminal selection while retaining both missing-predecessor and topology evidence;
- fail-closed branch, rejoined identity, and duplicate-child selection while future invisible
  branches leave an earlier linear visible history unchanged;
- exact manifest-object binding that rejects equal-content substitution followed by authoritative
  manifest mutation;
- result-level manifest identity and content replacement rejection across public offset,
  eligible-reference, cost, and canonicalization access;
- distinct-object snapshot audit-time mutation rejection across every result and selection
  accessor while the unchanged golden canonical manifest/result digest values remain compatible;
- exact original reference-set and offsets identity binding, including coordinated valid-result
  replacement and coordinated nested history rewrite rejection;
- retained offset/decision alias rejection after nested authoritative event-identity mutation, and
  exact observation/context/decision/tuple identity rejection for coordinated equal-content graph
  substitution that preserves the golden structural digest;
- manifest-bound accessor rejection when exclusions, exclusions plus cost, or nested observation
  state are forged after result construction, including direct public cost reads;
- earlier replay stability when a later correction becomes visible;
- exclusion of a visible correction whose predecessor chain is not completely query-visible;
- retained unknown, unavailable, conflicted, incomplete, late, and superseded exclusions;
- finite positive references, finite non-negative costs, forged-total rejection, and ambient
  `Decimal` context independence;
- canonical/versioned manifests and reproducible result digests; and
- AST/field safety contracts excluding external-client and transaction/performance surfaces.

## Explicit exclusions

This slice contains no provider evaluation or activation change, provider payload, real or recorded
market data, network/browser/HTTP operation, credential or environment lookup, subscription,
vectorbt, research intake, walk-forward or holdout evaluation, Scout behavior, recommendation,
order, broker, execution, deployment, or later-milestone feature. External content is not consumed.
