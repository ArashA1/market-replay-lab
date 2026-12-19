# Milestone 7 Slice 2 evidence: deferred real-data validation code path

Requirement: active `REQ-RESEARCH-004`, gated empirically by active `REQ-PROVIDER-006` and
`REQ-VALIDATION-002`.

This evidence is code-and-contract evidence only. It contains no Massive request, credential read,
provider payload, acquired bundle, released holdout, LEAN empirical execution, `MATCH`, `WATCH`,
profitability claim, recommendation, or trading authority.

## Prepared-checkpoint transaction assurance

Provider-checkpoint schema 12 implements the approved immutable prepared-transition architecture.
A detached canonical candidate is fully validated before an exact expected-head/count guarded CAS
whose raw/manifest descriptors remain metadata-only. The frozen process-local preparation binds exact generation/PID,
semantic label/sequence, prior checkpoint bytes/digest/fingerprint, cached relevant raw/manifest
receipt and file bindings, request/artifact/content identities, deadline lineage, and candidate
bytes/state digest. Only the exact module-issued instance is consumable once; reconstruction,
copy, equal-content or cross-preparation substitution, tampering, and replay are rejected. The
final window performs only bounded process/generation/lock/control checks,
exact predecessor comparisons, `DIRTY` intent, checkpoint replacement, one existing-format receipt
append, clean-control publication, and new-object/descriptor verification. It does not read prior
provider content, replay receipt history, or rerun accumulated semantic validation.
The prepared binding also names the single durable expected-head receipt and the deadline-head and
horizon control files. Descriptor-relative pins retain every consumed predecessor inode through
the authority boundary that depends on it; small controls are digest-checked while raw/manifest
pins remain metadata-only. Adversarial same-inode content/ctime mutation and name substitution at
`PRECOMMIT_CAS`, after initial verification, leave no checkpoint or clean authority and retain
permanent generic invalidation. The synthetic E2E/LEAN installer consumes the detached checkpoint
returned by publication and proves that its stale prior digest differs from committed authority.
The old clean guard and prior checkpoint are also re-hashed through their retained descriptors
against frozen expected digests and `fstat`-verified immediately after their names are atomically
replaced. Same-sized in-place mutation with the original mtime restored therefore fails closed,
while raw/manifest descriptors remain metadata-only.

Synthetic failpoints cover pending commit, transport, raw publication, manifest publication,
candidate validation, precommit CAS, guarded BEGIN, checkpoint publication, receipt publication,
clean-control publication, and postcommit verification. Abrupt subprocess exits at every boundary
are observed by a fresh client that rejects old-generation enumeration. Every failure leaves the generation inert,
blocks retry/salvage/final-summary/downstream authority, preserves already committed raw/manifest
bytes, and emits at most a tombstone-bound diagnostic with one closed phase value. A complete
16-artifact production-shaped regression rejects receipt-history enumeration, raw/manifest rereads,
and semantic replay in the final CAS, asserts the existing 620-second local ceiling, and preserves
the exact 10,800-second hard cap. The current synthetic schema-12 route asserts 2,196 receipts
separately from the unchanged historical 2,198-receipt operational ceiling. These are local
synthetic tests only; no provider/API key,
private generation, probe, or empirical run was used.

## Post-probe empirical diagnostic implementation

The code-only v4 repair adds a separate frozen provider-neutral current-run empirical failure contract without
changing probe schemas, literals, bytes, or semantics. Its fields are exact built-in strings plus
an exact built-in integer-or-null status. Internal enum tokens are non-authoritative and are
converted only through identity branches to hardcoded literals; their attributes, equality, hash,
string, and representation are never consumed. Probe serialization uses its own equivalent
identity projection. Fixed adapter/application wrappers cover acquisition
control, session-0 membership and benchmark, grouped liquidity, selection finalization, and
selected calendar, ticker-events, splits, dividends, minutes, and finalization. They enter one
application `_EmpiricalFailureClosureCoordinator`, which alone owns the raw failure and opaque
operation identity for the attempt.

The coordinator marks its application reservation failed, invokes the command-only durable
tombstone operation, waits for durable scope consumption, generic tombstone creation, exact scope
revalidation, and exact tombstone revalidation, invokes command-only failed-generation abort, and
only then assigns its private `CLOSED` state. No closure evidence is returned or consumed across a
port. After `CLOSED`, the coordinator may invoke the stateless Massive classifier with only the raw
exception and opaque operation identity. That leaf has no mutable closure state, receipt, token,
vault, scope, owner authority, or ability to assign or prove `CLOSED`; it returns only canonical
primitive diagnostic fields. The coordinator then destroys raw traceback, cause, context, and
reference state. Private exception text, args, traceback content, payload, URL,
path, ticker, FIGI, request ID, headers, and arbitrary attributes are not classification inputs.
Every evidence and CLI crossing builds a fresh exact primitive value. A mandatory pre-`CLOSED`
failure calls the classifier zero times and destroys the pending raw state. A classifier/output
anomaly after `CLOSED`, crash/restart/recomposition, repeated closure, subclass, missing or mutated
field, illegal literal/pair/status, hostile object, or
reconstruction exception yields exactly all-`UNKNOWN` with null status. The generic tombstone is the
only durable failure authority and its failed scope contains only `record.json`; there is no
post-probe `diagnostic.json`, durable diagnostic API, claim/lease, serialization, readback, repair,
replacement, migration, recovery, or historical backfill. Diagnostics cannot grant retry, recovery, adoption,
holdout, scientific, provider, recommendation, or trading authority.

The M7 threat boundary trusts in-process Python private state. Structural tests cover supported
production interfaces and untrusted provider/public/caller values; debugger writes, monkey-
patching, hostile `object.__setattr__` against the coordinator, native-memory corruption, and
already-compromised code in the process are outside this slice and require OS/process isolation.

The application-owned private-root source contract is advanced from v3 to v4. v1, v2, and v3 stay
permanently inert, and equal-horizon use under v4 remains one-shot. This implementation and its
synthetic tests made no provider request, read no credential or private generation, accessed no
holdout, and performed no empirical or LEAN real-data run.

## Implemented boundary

- Frozen, slotted standard-library domain contracts model the exact 500-session horizon, bounded
  immutable bulk bundle/manifests/checkpoints, a complete two-phase selection-then-selected
  topology, a complete identity-eligibility/exclusion audit before session-19 ranking, and a
  separately evidenced benchmark-only SPY. Selection-source schema v3 prevents older receipts from
  satisfying this topology.
- One adapter-owned projection is shared by probe and empirical selection. It converts the complete
  private membership and benchmark records to the neutral policy/reason vocabulary, opaque
  `sid-v1-<sha256>` identities, `security_kind`, neutral semantic digests, and typed opaque source
  provenance. Only the adapter retains the exact private reverse identity map for later requests.
- The fixed six configurations use folds 0-239/240-244/245-319 and
  0-319/320-324/325-399. `Decimal` selection maximizes worst-fold post-cost SPY-relative return,
  then minimizes aggregate fold turnover, then uses stable configuration identity.
- Output-only performance is reconstructed from primitive orders, fills, quantities, prices,
  fees/costs, actions, cash, holdings, and completed-session valuations; caller summaries do not
  determine authoritative results. The portfolio contract reuses USD 100,000, 0.19 allocation,
  five positions, 0.95 gross exposure,
  and 0.05 reserve. The core model applies 0.0015 of executed notional per filled side and computes
  exact net return, multiplicative SPY-relative return, turnover, completed round trips, and
  close-sampled maximum drawdown.
- Fill groups must sum exactly to requested whole-share quantity within the authorized event;
  residual, unmatched, incomplete, or unclosed positions fail closed. Raw-price actions preserve
  stable identity, order splits before same-session dividends, exactly reconcile sourced
  same-session cash-in-lieu for split-created fractional shares, and reject unresolved delisting
  or cash-in-lieu economics. Multiple same-identity splits in one session fail closed rather than
  allowing action identifiers to select an economic order.
- Pre-holdout commitment requires both folds positive absolute and relative, 30 aggregate completed
  round trips, and drawdown no greater than 12 percent. The immutable commitment binds bundle,
  dataset, top-50, configuration, code, cost, split, fold evidence, and raw-holdout identity.
- An application-owned exact-identity issuance authority gates one atomic configuration-independent
  release of sessions 405-499 after purge 400-404; public construction, copying, or equal-content
  replacement grants no eligibility and there is no reset, arbitrary read, or second release.
- Before the first acquisition-port call, that authority atomically reserves one deterministic
  acquisition scope reconstructed from the exact frozen 500-session horizon plus fixed
  application-owned provider, schema, topology, and private-root source-contract identities.
  Caller spellings, generation identity, service objects, returned bytes, configurations, and
  strategy selection cannot re-key it. The reservation is permanently consumed on every
  acquisition outcome and binds exactly once to the subsequently derived raw-holdout identity.
The exact issued live generation and probe-summary digest are retained separately and must match
the first plan before any port I/O.
- The source identity is exactly `m7-private-root-source-contract-v4`; v1-v3 and same-v4/equal-
  horizon retry remain inert, with no historical diagnostic migration or backfill.
- Private path-bearing acquisition receipts and checkpoints remain inside the application-owned
  ledger. Outward bundle evidence is a graph-disjoint, non-locating manifest projection and cannot
  reveal or reconstruct the raw-holdout source path. Fixed public boundary failures destroy caught
  private tracebacks so frame locals cannot reveal ledger records, paths, raw bytes, or uninstalled
  preparations.
- The byte-only LEAN port executes one canonical case twice. Complete primitive canonical evidence binds
  decisions, orders, fills, fees, slippage, cash, holdings, portfolio, round trips, actions, and
  close valuations and reported accounting. The application independently reconstructs LEAN
  performance and never trusts summary totals or self-reconciliation claims. `MATCH` requires
  identical bytes and full event/accounting agreement,
  while core and LEAN P/L may differ under their independently reconciled cost models.
- Terminal `WATCH` requires `MATCH`, at least 20 holdout round trips, positive absolute and
  SPY-relative results under both cost models, and drawdown no greater than 12 percent. Everything
  else is `REJECT`; trading is always disabled.

## Authority and privacy boundary

The bulk port implementation, not a public report or constructor, must establish the persisted
complete probe `PASS` in its own live generation. A future empirical run starts a fresh private
generation and repeats the mandatory Massive probe before any bulk acquisition. Earlier `PASS`
evidence establishes feasibility only. Plans, reports, artifacts, manifests, checkpoints,
commitments, receipts, and terminal labels are copyable evidence and grant no provider, holdout,
recommendation, broker, execution, lifecycle, or publication authority.

## Synthetic verification

Synthetic and in-memory regressions cover top-50 selection, benchmark exclusion, exact partial-fill
and round-trip rejection, 15-bps cost and turnover equations, close-sampled drawdown, multiplicative
relative return, configuration tie-breaks, canonical byte round trips, two-run identity,
model-specific P/L reconciliation, same-generation bundle binding, commitment, one-time release,
and the WATCH gate. The lifecycle completion report records exact commands and fingerprints.
Hostile caller and `decimal.DefaultContext` regressions prove explicit local precision 28
`ROUND_HALF_EVEN` derivation and canonicalization.

The assurance replacement uses case/evidence schema v4 and one authoritative implementation. It
adds exact service-owned bundle plus twelve-fold anchoring, top-50 strategy identity policy, an
independently ticker-proven SPY benchmark lifecycle, complete release-chain and one-attempt
enforcement, independent Slice-1 IB fee and directional VolumeShare slippage derivation from
reference volume, and post-release
`WATCH`/`REJECT` exhaustiveness. Synthetic adversarial coverage rejects public/cross-service
promotion, bundle/fold/release substitution, boolean-designated fake or cash-only SPY, acquisition
scope re-key/refetch attempts, outward private-path traversal, forged costs/volume/direction,
partial fills, unexplained action sources, and old/missing/extra schemas. No empirical action was
performed.

The bounded membership repair adds production-shaped 1,766-row/174-exclusion coverage, absent and
null identity exclusion, malformed/wrong-type/duplicate/scope-drift rejection, response-order
invariance, the 50-name minimum, separate exact dated SPY ETF validation, shared probe/selection
constructors and validators, old-topology rejection, and the historical 342-request projection.
These are local
synthetic tests only; no provider or empirical generation was used.

The converged boundary repair adds one shared private-to-neutral projection, deterministic opaque
neutral IDs with an adapter-private reverse map, exact neutral policy and exclusion vocabulary,
neutral membership/benchmark semantic digests, `security_kind`, and typed opaque source
provenance. Selection/bundle/holdout source schemas v3 and LEAN case/evidence schemas v4 reject old
or provider-representation-bearing serialized evidence. Recursive synthetic coverage proves the
complete selection-through-LEAN evidence chain contains no adapter-private identity terminology.

## V5 ticker-events locator correction

The approved acquisition-only correction advances the application-owned private-root source
contract to `m7-private-root-source-contract-v5`; v1 through v4 remain permanently inert and the
same v5/equal-horizon scope remains one-shot. Selected ticker-event acquisition still begins with
the authoritative Composite FIGI. Only its exact first-request HTTP 404 whose transport-observed
final destination exactly matches the canonical original request, and which occurs before any
accepted FIGI page, permits the exact session-0 ticker as a locator. The decoder receives the expected Composite
FIGI separately from locator text, and every HTTP-200 envelope must return that identity before raw
or manifest persistence. Missing, different, conflicting, or ambiguous identity, non-404 primary
rejection, a later-page failure, every fallback failure, and undocumented HTTP-200 status all fail
closed. A matching `events=[]` is valid no-change evidence; a 404 is not.

The conservative request projection is 393, reserving the possible fallback for all 51 selected
and benchmark instruments while retaining the 500-request, byte, duration, and disk gates. The
change does not alter membership, ranking, the frozen cohort, SPY/ARCX or XNYS semantics, costs,
folds, purge, holdout, LEAN, provider tier, or trading-disabled state. Validation is synthetic and
local only; it performs no provider, private-generation, empirical, holdout, or real-data LEAN run.

## V5 growth-aware duration-model correction

The local metadata estimate now sums the post-addition target population for every projected
request. With `r` new requests and `e` existing requests, the exact integer work is
`18 * (r * (16 + 4 * e) + 4 * r * (r + 1) / 2)`. The named calibration constants, maximum of
linear-local and metadata-local estimates, two verification/reconstruction passes, 256 MiB/s read
floor, runtime enforcement, and 500-request/5-GiB/10,800-second caps remain unchanged.

For the V5 reference `r=393`, `e=17`, 1,215,534,911 estimated bulk bytes, and 999 existing bytes,
the model produces 6,168,528 metadata checks, a 3,734-second metadata-local allowance, 4,913
provider-pacing seconds, 10 verification seconds, and 8,657 bulk seconds. Adding the recorded
214.434175-second probe reference gives 8,871.434175 seconds, reported as 8,872 seconds.

The opt-in offline scale regression uses the real guarded publication path for 17 existing plus 393
new fixed-host synthetic requests. It rejects receipt-history reconstruction and unchanged-target
body verification during the hot phase, measures cumulative target metadata activity against the
6,168,528-check envelope, then forces cache loss and requires reconstruction of the complete
receipt journal and verification of every final target. Its measured result is recorded by the
lifecycle implementation report; the final exact run completed 393 measured requests in
2,253.704519 hot-phase seconds, emitted 4,323 guarded receipts, conservatively charged 1,863,213
post-request target metadata activities, and forced complete cache-loss verification of all 823
final targets. Those observations remain below the modeled 7,074-write, 6,168,528-check, and
3,734-second ceilings. The test fails if wall-clock durable work reaches that modeled local
allowance. No provider request, credential lookup, private empirical generation, holdout access,
or LEAN execution occurs.
