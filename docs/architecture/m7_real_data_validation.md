# Milestone 7 Slice 2: private real-data validation

Status: active local implementation; the first v4 empirical process failed closed during its
mandatory probe because framework Python had no default TLS trust anchors. It made four transport
attempts, received no HTTP status or provider bytes, reserved no empirical acquisition scope, and
reached no scientific stage. The standard-library adapter now loads the host-maintained
`/etc/ssl/cert.pem` only when Python's default context is empty and fails closed if trust remains
unavailable. The approved V5 correction advances only the private-root source contract and selected
ticker-events acquisition: an exact initial stable-identity HTTP 404 may use the authoritative
session-0 ticker as locator only when the transport-observed final destination exactly matches the
canonical original stable-identity request, while the selected stable provider identity remains the
sole accepted identity. Point-in-time
semantics, selection, holdout, and scientific gates remain unchanged. Pre-holdout evaluation, holdout release, and scientific
evaluation remain unperformed.
Requirements: `REQ-PROVIDER-006`, `REQ-RESEARCH-004`, and active `REQ-VALIDATION-002`.

## Authority and privacy boundary

This slice is personal, educational, non-professional, non-commercial research. Massive Stocks
Basic $0 is the selected evaluation plan; no purchase or upgrade is authorized. The only external
operation is a read-only REST GET to `api.massive.com`. `MASSIVE_API_KEY` is accepted only from the
execution environment and is used only in the Bearer authorization header. It must not enter a
URL, request identity, log, exception, raw path, manifest, checkpoint, report, test fixture, or Git.

All provider payloads and complete results belong under the nonsymlinked private root
`~/Private/ai-trading-lab-data/m7-massive`. Repository evidence may contain only
code, schemas, synthetic regressions, hashes, counts, timing, byte totals, and redacted conclusions.
The slice adds no account mutation, alert, journal, recommendation, brokerage, execution,
deployment, or Milestone 8 capability.

The SPY benchmark remains the exact same separately acquired instrument and remains benchmark-only.
Its provider primary-exchange identity is `ARCX`; the frozen 500-session evaluation calendar,
common-stock membership, minute classification, folds, configurations, costs, gates, and holdout
rules remain XNYS-based and unchanged. This correction grants no provider, scientific, holdout, or
trading authority.

## Acquisition boundary

```text
secret-free HistoricalDataRequest
  -> allowlisted relative endpoint/query -> standard-library HTTPS GET on fixed api.massive.com
  -> exclusive-root lock plus a fresh finite >=12.5-second monotonic startup cooldown
  -> exact private raw bytes written atomically and immutably
  -> generic RawArtifact provenance plus current-generation manifests and frozen horizon/checkpoints
  -> strict untrusted-JSON parsing and Massive translation in the outward adapter
  -> provider-neutral availability evidence at the application boundary
```

Redirects are rejected. A 401 or 403 fails immediately. Network failures expose only an exception
category and secret-free request ID. Private-storage and accounting failures are classified outside
transport recovery eligibility, so a local write failure can never be misreported or retried as
provider transport. Every private path remains beneath the verified external root and every created
file is owner-only.
Each invocation creates a fresh UUID generation beneath `generations/` while holding the one
external-root OS lock. It never enumerates, parses, adopts, migrates, repairs, resumes, or deletes a
prior generation. The complete 500-session horizon, counters, checkpoints, raw bytes, and manifests
are usable only by the current in-memory client and current generation. Any startup/control write
failure aborts that generation; interruption, ambiguity, malformed state, or probe failure leaves
its bytes inert forever, and failed generations publish no final summary. A later process always
starts a distinct generation with a new deadline
and a new 12.5-second monotonic cooldown. Typed publications validate the current generation,
request ID, semantic label, sequence, canonical path, and content hash. Raw lineage uses the
existing generic provenance/availability contracts; unknown provider publication time is recorded
as inferred-at-ingestion rather than invented. Every manifest decode revalidates the exact
adapter-owned Massive provenance, source/reference, identity/path/status/type, temporal equality,
and quality finding.

The OS lock is the verified direct-parent directory inode. It is acquired before the named external
root is opened and verified, so replacing either the visible owner-only marker or the external-root
pathname cannot create another compliant lock domain. Private publication then walks from the
verified root descriptor with `O_NOFOLLOW`, uses same-directory `dirfd` link/replace, and rechecks
parent inode identity. A swapped publication parent can therefore only fail and leave the current
generation inert; it cannot redirect a write. Schema 3 horizons and manifests, schema 12 provider
checkpoints, schema 8 metrics, and schema 4 probe reports are current-generation formats only. Metrics schemas 1 through 7
are rejected from `schema_version` before any other field is read, and `probe/latest.json` is not a
metrics or compatibility source. The current-generation control journal's durable
`DIRTY`/`RECEIPT` phases are current-process write-commit evidence only; no receipt grants restart,
legacy compatibility, or cross-process adoption authority.

Provider-checkpoint adoption uses Alternative 1: a frozen module-private prepared transition owns
detached canonical candidate bytes while the previously committed checkpoint remains untouched.
The module issues that exact object once to its creating PID/generation; copying, rebuilding,
equal-content substitution, cross-preparation substitution, or replay consumes no authority and
burns the outstanding issuance.
Preparation completes accumulated raw/manifest, semantic, horizon, deadline, and filesystem
validation before the final CAS and retains only typed current-process predecessor bindings. The
final window compares the exact clean head/count, prior checkpoint bytes/state/fingerprint, cached
relevant receipt/file bindings, and bounded root/state/probe/raw/manifest directory fingerprints
and entry sets plus the receipt-journal fingerprint. It also opens only the exact expected-head
receipt and the bounded deadline-head and horizon control targets to compare their prepared
fingerprints/content digests. Every consumed predecessor is opened descriptor-relative and its
exact inode remains pinned: small controls are digest-checked, raw/manifest targets are
metadata-only, all names/inodes are re-proved after the precommit boundary, and unaffected
predecessors remain pinned through postcommit verification. The prior checkpoint and clean guard
remain pinned until their respective guarded replacements no longer depend on them, with an
immediate descriptor-bound re-hash against the frozen expected digest plus stable `fstat` of each
detached old inode after replacement. The CAS then publishes `DIRTY`,
replaces the checkpoint, appends and verifies one existing-format receipt, publishes clean control,
and reopens only the checkpoint, new receipt, guard, and retained control descriptors. No raw body
is reread, no historical receipt is enumerated or reconstructed, and no semantic graph is rerun in
that window. Schema 11 and older generations are inert and have no migration, resume, adoption, or
reconstruction route.

Every authority-bearing filesystem operation additionally retains one transaction-scoped binding
for the verified parent, external root, generation ancestry, mutable state directories, receipt
journal, compact control, and each consumed target. Legitimate entry or metadata changes never
waive stable device/inode/mode/owner/group continuity. Receipt suffixes are appended and reread
through the same held journal descriptor and their exact bounded names, bytes, and fingerprints are
re-proved both before control publication and immediately before cache installation. The object
actually opened for every authority read must match the target fingerprint admitted by that
transaction, and an authority-sensitive absence must still complete canonical ancestry
revalidation. The compact control fingerprint must equal the final snapshot's guard fingerprint
before cache installation. Generic durable mutations re-open the exact written object after
temporary cleanup and canonical parent/root convergence before returning. Empirical create-once
claims retain exact prerequisite directory/record bindings across raw, release, and terminal
phases, and re-prove every prerequisite, new record, generation-open state, and canonical ancestry
at each complete transition boundary. Any mismatch fails closed without installing provisional
trusted cache state. Normal cache-hit operations inspect only current target metadata and the
bounded new receipt suffix; immutable historical receipt enumeration, reading, hashing, copying,
or reconstruction occurs only during startup or explicit cache loss.

Only controlled relative endpoint shapes and endpoint-specific non-secret query names cross URL
construction. Absolute caller URLs, userinfo, fragments, redirects, authorization material,
repeatedly encoded secret names, short or wrapped reversible Base64 credential forms, and the
configured key fail closed before pagination parsing, request construction, or pending-checkpoint
identity. Credential screening operates on bytes and parsed objects as well as text, recursively
covering every intermediate percent layer, whitespace-folded and nested Base64 with arbitrary
UTF-8 wrappers, JSON escaping, and compositions of those transforms. Folding uses Unicode
whitespace semantics, including nonbreaking and em spaces, before byte-level decoding.
Untrusted response bodies and private JSON values are screened before any raw or report freeze.
Valid JSON is traversed structurally through string keys and values, and reversible Base64
candidates are bounded below by the configured key's possible encoded length, so ordinary numeric
market-data fields cannot exhaust or spuriously trip credential scanning. Duplicate keys and
non-finite JSON numbers are rejected during that pre-freeze traversal rather than being collapsed
or deferred until semantic parsing.
The configured key remains header-only and sanitized errors disclose only the secret-free request
identity or failure category. Both pacing and the per-request timeout must be finite and bounded.
Every outer generation or operation lease begins its fresh 12.5-second monotonic cooldown only
after acquiring the stable parent lock; time blocked behind another process earns no pacing credit,
while nested operations do not reset the lease. The current generation's non-resetting monotonic
deadline also bounds transport startup and is rechecked after every single-read streaming chunk.
Wall timestamps never grant request permission; equal wall observations still require the full
monotonic interval.

### Disable and removal procedure

Disable provider access by not invoking the Massive validation interface, removing
`MASSIVE_API_KEY` from the process environment, and revoking or rotating that credential in the
provider account. Host or firewall policy may additionally deny egress to `api.massive.com`; the
client has no background service, scheduler, broker connection, or other transport path. A disabled
run fails closed before its first GET when the credential is absent.

Disabling access never deletes evidence automatically. The external private root, immutable raw
artifacts, manifests, reports, and cumulative accounting remain owner-only until a separately
authorized retention decision disposes of them. Removal of the adapter or interface is likewise a
separate repository change and does not revoke an already issued credential or erase retained
private data. The secret-free request IDs, hashes, counts, and terminal report provide the audit
record for confirming where acquisition stopped without copying credentials or payloads into Git.

## Mandatory probe gate

The versioned local XNYS calendar derives exactly 500 completed sessions, including regular US
market holidays, the 2025-01-09 closure, timezone-aware UTC opens/closes, and early-close evidence.
The fixed-horizon early closes are pinned to QuantConnect LEAN `2.5.17924` market-hours source
commit `5767a8f870e7d1b746b665fe7664b5d9f62c8142`: 2024-11-29, 2024-12-24,
2025-07-03, 2025-11-28, and 2025-12-24, all at 13:00 America/New_York. The minute sample uses the
latest of those exact entries and fails closed when that evidence is missing or malformed.
Before bulk work the provider must then prove:

- complete, date-scoped active XNYS common-stock membership across at most five
  path/query-scope-bound pages. Ranking eligibility requires exact active/XNYS/common-stock
  semantics, unique tickers, and valid unique stable provider identities. A row whose identity is
  absent or null is deterministically excluded and privately accounted; malformed, wrong-type,
  invalid, duplicate, ambiguous, or scope-drift evidence fails closed. Ticker text is never an
  identity fallback, and fewer than 50 eligible names blocks ranking;
- one separate exact session-0 dated SPY detail proving active ARCX ETF semantics and a valid
  unique stable provider identity. This identity is benchmark-only, is distinct from every
  eligible common-stock identity, and can never enter the ranked universe;
- inactive/delisted access with a stable provider security identity preserved at session 0;
- explicitly unadjusted minute aggregates for IBM, JPM, and KO over four deterministic regular
  sessions plus the latest qualifying early-close session in the fixed horizon. Because the
  provider emits an aggregate only when qualifying trades exist, missing regular intervals are
  accepted as absent observations and are never fabricated or forward-filled. Every returned bar
  is instead classified as premarket, regular, or after-hours on its same frozen XNYS local session
  date, with the early-close regular window ending at exactly 13:00 America/New_York;
- split, dividend, ticker-change, grouped-daily, and calendar-compatible evidence; and
- an estimate within 500 requests, 5 GiB raw, three hours, and free disk of twice estimated raw
  bytes plus 2 GiB. Each minute sample receives a dense 1,770-minute regular-session floor so sparse
  returned bars cannot understate the estimate, while its observed extended-hours density remains
  above that floor. Ceiling arithmetic projects the worst per-symbol returned-bar and byte result
  across all 51 minute symbols; pagination uses that projected returned-bar count against the fixed
  horizon's exact 194,100 regular minutes. Delisting evidence must be a canonical date or full UTC
  timestamp containing hours, minutes, and seconds
  whose date falls within the frozen horizon. Projected request duration uses the adapter's actual
  finite configured interval (never less than 12.5 seconds) with ceiling arithmetic. Local work is
  bounded by the historical measured 126-request, 2,198-receipt, 466-target concrete-route
  ceiling. Its offline verification file, including both actual local LEAN executions and forced
  cache-loss reconstruction, completed in 518.71 seconds. The current schema-12 synthetic route
  asserts its exact 2,196 receipts separately and does not lower that ceiling. Hot guarded writes
  scan stable metadata for
  the complete target set and reread only a newly published or metadata-changed target. Admission
  therefore scales the measured local ceiling by guarded-write/target-file work, charges target
  bytes once for publication verification plus one complete startup/cache-loss reconstruction,
  and never charges the complete accumulated raw target set once per guarded mutation. The
  conservative 620-second ceiling remains grounded in the earlier instrumented exact 125-request,
  2,184-receipt, 463-target production-shaped route with both actual local LEAN executions and one
  forced complete cache-loss reconstruction. The route completed in 596.79 seconds: 6,816 composite
  captures took 346.98 inclusive seconds, 6,808 retained-snapshot closures took 130.87 inclusive
  seconds, 34,032 bounded final file reopens took 1.38 seconds, all four empirical transitions took
  0.03 seconds, and the complete 2,184-receipt reconstruction took 0.32 seconds. No hot
  receipt-history scan occurred. Admission retains a conservative 620-second local bound, 23.21
  seconds above the
  completed instrumented route. The old final-population approximation charged every guarded write
  against every target that would exist after the complete bulk run. The corrected envelope charges
  each request against its post-addition population. For `r` bulk requests and `e` existing requests,
  exact integer metadata work is
  `18 * (r * (16 + 4 * e) + 4 * r * (r + 1) / 2)`. Integer ceiling division then scales that work
  against the unchanged 2,198-write, 466-target, 620-second benchmark. The maximum of this result
  and the unchanged linear local estimate remains authoritative, followed by the unchanged two
  target-verification passes at the 256 MiB/s floor. For V5, `r=393` and `e=17` yield 6,168,528
  metadata checks, 3,734 metadata-local seconds, 4,913 pacing seconds, 10 verification seconds,
  and an 8,657-second bulk estimate. Adding the recorded 214.434175-second probe reference yields
  8,871.434175 seconds and a reported ceiling of 8,872. These values are deterministic feasibility
  arithmetic, not approval for a provider run. The V5 empirical topology projects exactly 393 bulk
  requests: dynamic bounded membership pages and the separately dated SPY detail remain included,
  while all 51 selected/benchmark ticker-event requests conservatively reserve an exact-404 ticker
  locator fallback whose final response destination must exactly match the canonical original
  stable-identity request. Response bytes and provider runtime are not invented; a future authorized
  generation must derive them from its own current probe metrics while preserving the 500-request,
  5-GiB, and 3-hour hard caps. A final current-generation metrics snapshot is captured in provider
  evidence, and the application uses that one locked snapshot for caps, projections, and reporting.

  An opt-in offline V5-scale benchmark executes 17 warm-up requests and 393 additional fixed-host
  synthetic requests through the real guarded publication implementation. It conservatively charges
  every request's actual receipt delta against that request's full post-addition hot target
  population, rejects any hot receipt-chain reconstruction or unchanged-target body verification,
  then clears the cache and requires one complete receipt reconstruction plus verification of every
  final target. The benchmark must stay below both the exact 6,168,528-check growth envelope and its
  3,734-second local allowance. It uses no provider, credential, holdout, or LEAN route.

  The schema-12 production-shaped regression prepares the complete 16-artifact dynamic one-page
  probe topology, then instruments the final checkpoint CAS to reject any receipt-history
  enumeration, receipt-chain reconstruction, prior raw/manifest content read, or semantic replay.
  It asserts that this final window remains below the existing 620-second local ceiling and that
  `MAXIMUM_DURATION_SECONDS` remains exactly 10,800; it performs no provider or empirical run.
  The generation starts one
  non-resetting monotonic three-hour deadline; a stricter supplied budget may only shorten it.
  Restart never resets a prior deadline or elapsed duration because restart cannot resume that
  generation. Every new client owes a fresh 12.5-second monotonic cooldown before its first request.

  Inactive continuity uses exactly five deterministic candidates from the 1,000-result inactive
  response. Candidates have unique safe tickers, stable identities in the provider's exact
  12-character uppercase ASCII format with its constrained alphabet and valid terminal check digit,
  strict horizon-bounded delisting dates, and canonical descending ticker order independent of
  provider response order. A stable identity equal to its ticker is rejected even when both strings
  independently satisfy their respective syntax.
  The probe issues and checkpoints all five fixed date-scoped session-0 detail requests, adding
  exactly five request shapes and five artifacts. It
  selects the first candidate whose detail is active XNYS/CS at session 0 and has the exact same
  validated, ticker-distinct stable identity. Same ticker text or agreement of auxiliary issuer/share-class fields is
  never continuity evidence. Candidate-specific missing, malformed, or mismatched detail is skipped;
  no matching candidate fails closed. Actual request, byte, and elapsed-time accounting includes all
  five attempts, and the ordinary 500-request, 5-GiB, three-hour, pacing, retry, and disk projections
  remain unchanged. Ticker-event capability uses a separate deterministic witness for the public
  SQ-to-XYZ change effective 2025-01-21. The probe checkpoints an exact date-scoped XYZ detail
  immediately before events authority, requires active XNYS/CS evidence and a provider-format,
  check-digit-valid, ticker-distinct stable provider identity, then addresses the events endpoint only by that
  stable identifier. This adds one bounded request and artifact to the fixed probe suffix; the
  complete repaired topology contains 16 to 20 artifacts depending on membership pagination;
  actual bytes, requests, elapsed time, pacing, caps, progress, and current-plus-bulk projections
  include it. The provider-faithful timeline may include current XYZ and canonical history before
  the 500-session horizon, but not dates beyond frozen authority. It must contain the exact
  2025-01-21 XYZ transition and distinct earlier SQ evidence and must not contain duplicate or
  conflicting transitions. Historically reusable ticker text never addresses this request.

  One PID-bound reentrant thread/process exclusive-root lock spans generation creation, horizon,
  deadline, transport, checkpoint, raw/manifest artifacts, progress, and final-summary publication.
  A forked child rejects an inherited client and must create a fresh client and generation after
  independently acquiring the root lock. Typed targets validate generation, request, semantic,
  sequence, path, and hash bindings before use. Failed or ambiguous writes abort the generation;
  no cleanup, recovery, migration, or adoption path exists. Only a fully successful current-process
  probe may atomically publish the reserved typed `final-summary.json`; caller-supplied PASS fields
  cannot substitute for a complete checkpoint, artifacts, checks, horizon, and metrics binding.
  Failed generations publish no final summary. A file physically linked before an ambiguous
  durability failure remains inside that tombstoned generation and has no publication authority.
  Transport timeout is computed only after current-generation accounting plus final positive
  budget and pacing checks.

A failed probe may report in-memory progress from its current-generation completed prefix.
Completed labels must form the exact acquisition prefix;
request identities must be unique, and each immutable manifest request must match its label and
semantic category. Page 2 must exactly match the frozen page-1 `next_url`, each bounded detail
request must match its deterministic candidate. The ticker-event witness detail must match the
fixed ticker and effective date, and the events request must use the exact provider-format,
check-digit-valid, ticker-distinct stable identifier validated from that detail. Completed and
pending checkpoint states independently recompute the inactive continuity winner and the
ticker-event capability predecessor and reject symbol-addressed, missing, changed, cross-witness,
or wrong-order authority. Its terminal
report therefore records exact request, byte, and cumulative-duration
progress plus the canonical digest of every verified partial artifact. If that snapshot cannot be
constructed, report progress fields are explicitly `null` and availability is `false`. The failed
generation remains inert and publishes no final summary.

When acquisition fails after the pending checkpoint commit, the pending interval is explicit and
every nested deadline, accounting, artifact, or guarded-control invalidation durably binds the same
generic reason hash from its first immutable invalidation. That generic `DIRTY`/tombstone evidence
is the sole durable failure authority. No diagnostic sidecar, publication, serialization, readback,
claim, lease, adoption, migration, recovery, repair, or backfill exists.

Only after the single application coordinator has completed the entire permanent closure sequence
and assigned its own private `CLOSED` state may it derive a provider-neutral diagnostic for the
current run. Classification failure or any malformed value becomes canonical all-`UNKNOWN` and
cannot affect the already-completed closure. The checkpoint, artifacts, manifests, final summary,
acquisition scope, and downstream evidence receive no diagnostic authority. The raised blocker
remains detached from the original exception with no explicit or implicit context. Neither durable
evidence nor CLI output may contain request identity, path, stable identifier, ticker, response
content or digest, credential, exception text or type, traceback, filename, URL, query, request ID,
headers, private provider identity, or operating-system detail. Classification changes no retry,
pacing, accounting, deadline, cap, endpoint, request, immutable-generation, progress, empirical
admission, recommendation, or trading behavior.

Post-probe empirical acquisition diagnostics are a separate current-run contract and do not overload
`ProbeFailureDiagnostic` or the schema-12 checkpoint phase. `EmpiricalFailureDiagnostic` contains
exactly four built-in primitive fields: `failure_class: str`, `phase: str`, `operation: str`, and
`http_status: int | None`. Its class vocabulary mirrors the probe vocabulary. Acquisition wrappers
enter the exact application `_EmpiricalFailureClosureCoordinator`, which alone retains the raw
exception and opaque operation identity. Its phases are `acquisition-control`,
`selection`, `selected-acquisition`, and canonical `UNKNOWN`; operations are closed over control,
session-0 membership/benchmark, grouped liquidity, selection finalization, and selected calendar,
ticker-events, splits, dividends, minutes, and finalization.

The coordinator's mandatory order is raw capture, application reservation failure, durable scope
failure, generic tombstone creation, exact scope revalidation, exact tombstone revalidation,
failed-generation abort, and private `CLOSED` assignment. `tombstone_acquisition(...) -> None` and
`abort_failed_generation() -> None` are command-only; no closure evidence crosses a port. Only
after `CLOSED` may the coordinator invoke the stateless Massive leaf classifier with the raw
exception and opaque operation identity. The classifier has no mutable closure state, receipt,
token, vault, scope, owner authority, or way to assign or prove `CLOSED`; it maps exact trusted
exception classes and operation identities to four canonical primitives and reads only a directly
held exact integer status in 100..599 for the three HTTP classes. The coordinator then destroys the
raw traceback, cause, context, and reference. Neither component reads exception text, args,
traceback contents, provider payload, URL, path, ticker, provider-specific identifier, request ID,
headers, or arbitrary attributes.

If tombstone creation/revalidation or abort fails, the pending failure is discarded without
classification and the coordinator never reaches `CLOSED`. Classifier/output failure after
`CLOSED`, crash/restart/recomposition, or a repeated closure attempt is canonical all-`UNKNOWN`
without retrying any closure step. The generic tombstone is the only durable
failure authority and contains only `record.json`; no post-probe diagnostic publication/readback,
`diagnostic.json`, diagnostic claim/lease, serialization, adoption, migration, recovery, repair, or
backfill exists. Public application exceptions are fixed text and the controller retains only the
four safe fields. Every evidence and CLI crossing independently reconstructs a fresh
exact primitive value; subclasses, missing or mutated fields, illegal literals or pairs, invalid
status, hostile objects, or any reconstruction exception become exactly
`UNKNOWN`/`UNKNOWN`/`UNKNOWN`/`None`. Copied or forged diagnostics are inert evidence. They cannot permit retry, recovery,
adoption, final-summary publication, holdout access, scientific evaluation, provider capability,
recommendation, or trading.

Trusted in-process Python private state, including the coordinator's private memory, is trusted.
Supported production interfaces and untrusted provider/public/caller values cannot assign, prove,
or trigger `CLOSED`. Defending the trusted coordinator from debugger writes, monkey-patching,
hostile `object.__setattr__`, native-memory corruption, or already-compromised in-process code is
outside this M7 slice and would require OS/process isolation.

The first run on 2026-08-20 derived sessions 2024-08-21 through 2026-08-19, then made four bounded
attempts over 38 seconds for the first grouped-daily canary. It received no HTTP status or provider
bytes. A no-credential GET reached the host and returned an HTTP response category, while the
execution environment refused a separate credential-bearing diagnostic. That historical run
therefore stopped at its credential-bearing transport boundary.

A later user-run macOS Terminal smoke request authenticated successfully with HTTP 200 and returned
500 bytes. At that time, this established the account, key, host, and host-network path only; it did
not prove any required semantic category, entitlement breadth, coverage, reliability, or Basic-tier
sufficiency. A subsequent post-ARCX generation passed its complete same-generation probe, completed
selection, and stopped during selected acquisition at the first selected ticker-events response.
That later evidence does not retroactively enlarge the smoke response's meaning, and the failed
generation and its probe authority remain inert.

## Implemented deferred code path after a successful probe

The provider-neutral code path was initially completed without a provider request or acquisition.
The later post-ARCX generation passed its own complete probe, completed selection, and began selected
acquisition, but it stopped at the first selected ticker-events response before selected minutes or
actions, pre-holdout evaluation, holdout release, a LEAN empirical run, or a scientific result. Every
future empirical process must start a fresh private generation and pass the complete Massive probe
in that same generation. A prior generation's `PASS` may establish feasibility but is inert for
bulk admission.

The private bulk port atomically verifies its own persisted same-generation probe evidence before
performing a typed two-phase bounded acquisition plan. It first acquires and validates exactly
session-0 membership plus the 20 sessions 0-19 selection inputs, derives and freezes the top 50
only from that authority, and only then requests the selected 50 plus SPY minutes, actions, ticker
events, and calendar. Incomplete topology and selected-symbol acquisition before selection
authority fail closed. Copyable plans, reports, manifests, checkpoints, and
receipts are evidence only and cannot establish probe admission, resume a generation, or create a
release. The plan remains inside 500 requests, 5 GiB, and three hours. Its immutable bundle binds
the exact dataset/generation and a contiguous checkpoint prefix covering session-0 membership,
sessions 0-19 grouped summaries, the frozen top-50 plus SPY minute inputs, corporate actions,
ticker events, and calendar evidence. Any abort tombstones the current generation; no prior state
is adopted or repaired.

Probe and empirical decoding share one exact ticker-events result envelope containing `events`, one
stable-identity field, and two inert string metadata fields. The returned stable identity must equal
the stable identity in the request. The inert metadata is type-checked but never becomes identity,
ranking, or scientific input, and only the validated ticker-change timeline crosses inward. Missing,
unknown, wrong-identity, malformed, or non-list event evidence fails closed.

For each exact stable identity, the exact date-scoped XNYS membership record owns the ticker at
session 0. A structurally valid ticker event strictly before session 0 is historical continuity
context only and cannot override, veto, exclude, replace, or rerank that membership. An event
effective exactly on session 0 must agree with membership. Events after session 0 through session
499 remain authoritative transitions and must be canonical, unique, ordered, non-no-op,
horizon-bound, and bound to the same request identity; ambiguity or contradiction fails closed.
The ticker-events endpoint never outranks the exact point-in-time membership record.

Before probe membership summaries or empirical selection evidence cross inward, one adapter-owned
projection consumes the complete private membership and separately validated SPY records. It maps
private policy and exclusion vocabulary to exact neutral constants, derives opaque deterministic
`sid-v1-<sha256>` identities, builds neutral membership and benchmark semantic digests, and retains
the private source only as typed opaque provenance. A private reverse map from neutral ID to the
exact provider identity remains inside the adapter for later requests. Domain selection,
liquidity, bundle, holdout, and LEAN evidence never receives the provider identity representation.

Before the first bulk-port call, application composition validates the exact frozen 500-session
probe horizon and derives one reservation identity from its calendar/session bytes plus fixed
application-owned provider, dataset-schema, topology, and versioned private-root/source-contract
identities. The source-contract version advances only with an independently approved engineering
change to that acquisition contract. Version 4 permits one new scope for this code-only diagnostic
repair while versions 1, 2, and 3 and every prior failure claim remain permanently inert. No
historical failure receives a diagnostic migration or backfill.
Generation IDs, plans, service
objects, and caller-provided scalar spellings do not participate. The reservation is consumed
atomically and permanently before I/O. A second composition under the same source-contract version
and equal horizon cannot re-key the scope, including when its generation label differs.
Separately from that generation-independent key, composition privately retains the exact live
horizon generation and issued probe-summary digest. The first plan must match both before scope
reservation or port I/O; this comparison cannot create a second scope.

After topology validation, the application constructs and installs one live bundle preparation
under the exact service instance. Its private registry retains weak references plus graph-disjoint
manifest, checkpoint, receipt, universe, generation, bundle, and dataset anchors. Selection is
possible only after that service independently rebuilds and installs all twelve exact fold results
(six configurations times two folds) against that preparation. Public values, copies, equal
reconstructions, cross-service values, digests, receipts, bindings, and fold objects remain inert;
duplicate installation fails closed.
Public methods destroy every caught private-ledger traceback before raising a fixed fail-closed
boundary error, so frame locals cannot expose path-bearing records, raw bytes, or uninstalled
preparations. Exact released identities consume their one terminal attempt before structural or
primitive reconstruction.
Path-bearing artifact manifests and checkpoints remain solely in that private registry. The
outward acquired-bundle evidence projects only the non-locating bundle-manifest summary and frozen
universe, so it cannot disclose a filesystem locator for the sealed raw holdout before release.

### Universe, splits, and configurations

Session 19 freezes exactly 50 non-benchmark stable instrument identities by the median of raw
close times volume over every session 0-19. Higher median dollar volume wins; stable identity is
the deterministic tie-break. SPY is separately retained as benchmark-only only when its complete
selection record carries canonical SPY ticker evidence; a generic benchmark boolean cannot mint
benchmark authority for another security. Later delisting or
ticker history stays attached to the same stable identity and never rewrites the frozen cohort.

The canonical six-case momentum/RVOL grid is evaluated in exactly two expanding folds:

- train 0-239, purge 240-244, validate 245-319; and
- train 0-319, purge 320-324, validate 325-399.

Authoritative results are reconstructed from primitive orders, fills, quantities, prices, costs,
corporate actions, cash, holdings, and completed-session valuations. Caller-supplied equity,
notional, return, turnover, round-trip, drawdown, and gate values are evidence only and never feed
an authoritative result. Every Decimal operation and canonicalization uses an explicit local
precision 28 `ROUND_HALF_EVEN` context, independent of caller and `DefaultContext` state. Selection
maximizes the worst fold's post-cost
SPY-relative return, then minimizes aggregate fold turnover, then uses stable configuration ID.
Vectorbt may screen but never owns these calculations or the commitment decision.

### Portfolio and performance semantics

Strategy and SPY evaluations use USD 100,000 starting equity and the Slice-1 long-only,
whole-share convention: 0.19 per selected instrument, no more than five positions or 0.95 gross
exposure, with 0.05 retained as cash/fee/slippage reserve. The core cost is 0.0015 of executed
notional for every filled entry or exit side.

Every strategy primitive identity in orders, fills, actions, close valuations, reported holdings,
and round trips must belong to the exact issued session-19 top 50. SPY primitives use only the
separately frozen benchmark identity. SPY must contain one real whole-share 0.19-allocation
entry-to-exit lifecycle spanning the evaluation window and its exact close at every completed
session. Missing, cash-only, selected-universe, or substituted benchmark evidence fails closed.

The exact equations are:

```text
net_return = ending_equity / starting_equity - 1
spy_relative_return = (1 + strategy_net_return) / (1 + spy_net_return) - 1
turnover = sum(abs(executed_quantity * execution_price)) / starting_equity
maximum_drawdown = max(1 - equity_t / max_equity_through_t)
```

Turnover includes entry and exit fills but excludes dividends and corporate actions. Performance
samples starting equity and every completed XNYS session close after same-session fills and
actions. Every held identity must have one unambiguous valuation at each close.

Same-session replay chronology is semantic rather than identifier-derived: canonical corporate
actions run first, scheduled entry/MOO orders run before exit/MOC orders, and stable identity is
the deterministic tie-break inside an event class. Pre-holdout decoded action records may cover
only sessions 0-399; sessions 400-499 remain absent from application preparation authority.
Released action records must cover only sessions 405-499 and every record must bind the exact
sealed raw artifact before terminal portfolio reconstruction.

One completed round trip is a stable position that moves from zero to positive and returns fully
to zero at its scheduled exit. The core never invents partial fills. An independent engine may
emit multiple fills for one order only when their exact quantities sum exactly to the requested
whole-share quantity inside the authorized entry/exit event. Residual, unmatched, incomplete, or
unclosed positions invalidate the applicable performance gate.

Raw-price action processing preserves stable identity. Splits precede dividends on the same
effective session; dividends credit cash; ticker changes create no economic return. A delisting,
ambiguous action, or cash-in-lieu requirement fails closed unless its economics are sourced and
exactly reconciled. When a split produces a fractional post-split quantity, one exact same-session
cash-in-lieu record must supply the cash price per fractional post-split share; replay floors only
the whole-share holding and credits the exact fractional quantity times that sourced price.
Missing, duplicate, or unpaired cash-in-lieu evidence fails closed.
Multiple splits for one stable identity on the same session also fail closed because the source
contract carries no independently authoritative same-type chronology; action identifiers may not
choose financial ordering.

### Commitment, holdout, and independent engine

Pre-holdout acceptance requires each fold to be positive both absolutely and relative to SPY, at
least 30 aggregate completed round trips, and maximum drawdown no greater than 12 percent. Only
then can one immutable commitment bind the exact private dataset and bundle identities and digests,
frozen top-50, exact fold/session ranges, selected configuration, code/cost/split versions,
primitive evaluation evidence, authoritative result digests, and complete fold evidence.

The application-owned issuance authority binds exact live preparation, commitment, and service
identities before the private release ledger atomically claims the configuration-independent raw
holdout exactly once: purge sessions 400-404, then release sessions 405-499. Public construction,
copying, replacement, or equal-content reconstruction creates no eligibility. It exposes no reset, replacement,
arbitrary-range read, or second-release operation. After release there is no retuning, refetching,
configuration replacement, or retry.

The installed release record revalidates the complete chain: exact live bundle preparation and
commitment objects, bundle/manifest/dataset/universe identities and digests, purge 400-404,
holdout 405-499, exact integer ordinal one, raw digest, release identity, exact receipt object, and
complete receipt digest. Terminal validation atomically consumes its single attempt before
inspecting portfolio or engine primitives, so malformed evidence or engine failure cannot create a
retry.

The real-data LEAN boundary accepts one canonical byte case and returns only primitive canonical
accounting evidence. Two separately executed results must be byte-identical. The application
independently reconstructs orders, fills, fees, slippage, cash, holdings, actions, close valuations,
portfolio values, and completed round trips; claimed totals, digests, and self-reconciliation flags
have no authority. `MATCH` requires equal strategy
decisions, stable identities, order quantities/times and action semantics, plus complete
order/fill/fee/slippage/cash/holding/portfolio/round-trip accounting. Core and LEAN P/L need not be
equal: each must reconcile exactly under its own cost model (core 15 bps per filled side versus
LEAN `InteractiveBrokersFeeModel` and `VolumeShareSlippageModel(0.025, 0.1)`). Any unexplained
event or accounting difference is `MISMATCH` and terminal `REJECT`.

Canonical case/evidence schema v4 carries each order's base execution reference price, slippage
reference price, and strictly positive reference volume. The application derives
`volume_share = min(quantity / reference_volume, 0.025)`, directional per-share slippage
`slippage_reference_price * 0.1 * volume_share^2`, and the order fee
`min(max(quantity * 0.005, 1), fill_value * 0.01)`, quantized to `1e-18`. Reported order
fee/slippage evidence must exactly match; fills must sum to the exact order quantity. Old,
missing, or extra schema fields and unbound closes fail closed.

`WATCH` requires two byte-identical LEAN runs, complete `MATCH`, at least 20 holdout round trips,
positive absolute and SPY-relative holdout performance under both cost models, and maximum
drawdown no greater than 12 percent. Every other terminal outcome is `REJECT`. Both labels are
research evidence only: neither recommends, promotes, deploys, trades, or grants authority.
`PROVIDER_BLOCKER` is probe/pre-empirical evidence only and cannot be a post-release outcome.
