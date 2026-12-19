# System Boundaries

**Status:** Accepted architecture for staged implementation

**Current implementation milestone:** 7 Slice 2 - private real-data acquisition/probe boundary plus
provider-neutral deferred bulk, walk-forward, one-time holdout, and real-data LEAN validation code.
The first v4 empirical process failed closed during its mandatory probe because the selected
framework Python runtime had no default TLS trust anchors. It made four transport attempts, read
zero response bytes, received no HTTP status, reserved no empirical acquisition scope, and reached
no scientific stage. The adapter now retains its standard-library HTTPS boundary while loading the
host-maintained `/etc/ssl/cert.pem` only when Python's default context is empty. This transport-only
repair did not revise source contract v4, provider requests, point-in-time semantics, selection,
holdout, or scientific gates. The approved V5 acquisition correction now adds only an
identity-bound ticker-locator fallback after an exact initial stable-identity HTTP 404 whose
transport-observed final destination exactly matches the canonical original request, and advances
the private-root source contract to v5. Holdout release and real-data LEAN execution remain unperformed;
Slice 1 local independent LEAN validation and the approved Milestone 6 slices remain intact.

## Architectural objective

AI Trading Lab is a modular, AI-assisted quantitative-trading research platform. Its permanent
center is a framework-independent custom core. External data providers, research engines, agent
interfaces, workflow tools, and brokers are replaceable integrations and are never allowed to
become the owners of strategy or risk policy.

Milestone 1B implemented immutable, framework-independent domain vocabulary and narrow,
application-owned persistence ports for experiments, recommendations, and journals. Milestone 2
work adds effective-dated, provenance-bearing instrument assignments with conflict-safe historical
resolution; generic raw-data/provenance models; independent source-availability, local-ingestion,
revision-availability, normalized-parsing, and recording cutoffs; quality/conflict and exact-
content-deduplication contracts; canonical immutable snapshot manifests; typed source ports; and a
standard-library filesystem byte-store adapter. Metadata persistence remains behind application
ports.

Milestone 3 adds only locally retained, license-evidenced static AAPL and SPY sample parsing plus a
clearly synthetic regression fixture. It implements immutable daily bars, completed sessions,
corporate actions, universe membership, provider-neutral historical ports, a local DuckDB/Parquet
typed immutable-snapshot adapter, a deterministic momentum/RVOL scanner, and an experimental
costed baseline simulation. Snapshot reads preserve session, asset class, provenance, knowledge,
revision, quality, actions, membership, identity assignments, and retained conflicts rather than a
lossy bar projection. It adds no live provider adapter, refresh loop, scraper, recommendation
engine, API, risk decision, broker integration, or execution surface.

Milestone 4 adds frozen public-document envelopes, BMO/AMC calendar evidence, immutable estimate
versions, release-family identity, and disclosure-document envelopes.  Its local JSONL metadata
adapter is append-only and its source adapters are deliberately disabled placeholders for SEC,
Benzinga, issuer IR feeds, wire discovery, government, House, and Senate sources.  The boundary
validates untrusted synthetic response/feed payloads but includes no HTTP client, provider
connection, credential, account, browser, scheduler, recommendation, broker, or execution path.

Milestone 5 adds frozen, slotted contracts for exact synthetic-document source spans, attributable
earnings/guidance/cash-flow/valuation/positioning/sector/disclosure facts, effective-dated mapping
outcomes, fact revisions/conflicts, surprise calculation, reaction state transitions, and
deterministic actionability. Recommendations carry their full five-cutoff/as-of evidence context,
explicit intraday/multi-session/longer-research horizon, and validity window. An application-owned
LLM router protocol accepts only untrusted typed candidates with exact spans from accepted-quality
artifacts; deterministic validation repeats that quality gate, and its inactive aliases have no
vendor import, adapter, credential, environment lookup, or network path. Policy-versioned ranking
retains raw score components and every exclusion decision. This milestone uses only
fictitious synthetic EQUITY replay documents and adds no source activation, provider, dashboard,
alert, backtest, broker, order, execution, or risk-override surface.

The first approved Milestone 6 slice is the provider evaluation and replay contract foundation. It
adds only frozen, provider-neutral local evidence contracts for the labels Alpaca Free, FMP Basic,
SEC EDGAR, and issuer IR. Each candidate declares only locally configured applicable capabilities;
a composite outcome covers generic roles across the four labels. Local documentation and synthetic
records can exercise contract validity but cannot be empirically verified or production-usable.
Structurally complete sourced-evidence metadata can expose a distinct evidence-completeness outcome,
but source-specific authorization remains deferred under `REQ-PROVIDER-006`; therefore every
current provider, replay, and composite production outcome fails closed. The synthetic
temporal-cutoff regression proves only that local metadata after a cutoff is excluded. This slice
has no provider payload, provider client, browser, HTTP, credential, environment lookup,
subscription, raw provider-data retention, provider activation, recommendation, market-performance,
broker, or execution surface. That slice does not implement vectorbt, research intake,
walk-forward validation, holdout isolation, or Scout work.

The second approved Milestone 6 slice is a pure local saved-event delay replay. Frozen, slotted
domain contracts retain fictitious reference observations at exactly 1/5/15/30/60 seconds,
explicit event/replay as-of values, five independent knowledge cutoffs, immutable revision
lineages, and finite `Decimal` reference/cost values. The application service selects only the
terminal knowable available revision at each delay, retains all excluded revisions and reasons,
and derives only a versioned one-side cost estimate. Canonical manifests bind experiment identity,
configuration, code, data snapshot, and cost versions to reproducible SHA-256 digests. The replay
is trading-disabled and has no fill, round-trip, P&L, market-performance, profitability,
recommendation, order, broker, execution, provider, network, or browser behavior.

The third approved Milestone 6 slice is the framework-independent research-validation core.
Frozen, slotted standard-library contracts bind canonical non-float configuration, stable
experiment/strategy/instrument identities, exact snapshot and code/data versions, versioned
`Decimal` research costs, five independent knowledge cutoffs, UTC timestamps, and a deterministic
walk-forward policy. The application layer exposes a digest-bound complete `HistoricalSnapshot`
projection with no holdout observations; complete visible revision histories, memberships,
identities, and conflict state remain attached for deterministic terminal selection. Release
revalidates the exact intake, source snapshot, configuration, code,
cost, split, prepared audit unit, and sealed fingerprint, then atomically claims a stable raw
holdout identity through an application-owned port. Both intake and release are trading-disabled.
The optional `REQ-RESEARCH-003` outward vectorbt adapter consumes only the exact sealed
`PreHoldoutResearchValidation`, whose object graph retains only the exact digest-bound sessions
0-54 projection. The application-owned issuance authority sits outside that caller-replaceable
prepared state. Before commitment registration, preflight exact-validates and canonicalizes the
65-session caller source only transiently. It derives a scalar full-source digest/attestation, an
authority-only canonical sessions 0-54 graph, a separately reconstructed returned preparation,
and a third separately reconstructed commitment graph. Those three graphs share no identity-
bearing value objects or non-empty tuple shells with the caller or each other. The candidate and
installed authority retain no complete source object and no canonical bytes containing sessions
55-64. Exact built-in `True` commitment acceptance is followed only by non-validating installation;
ledger mutation of its independent commitment graph cannot corrupt the authority or returned
preparation. A parallel module-owned identity anchor binds the exact preparation, authority
projection, returned projection, scalar attestation, and installed record, so equal-content
replacement, whole-record replacement, and cross-preparation substitution remain unissued while
weak-reference generation cleanup is preserved. Screening revalidation uses only the exact
authority-owned sessions 0-54 graph plus immutable full-source scalar bindings. The application
serializes a strict canonical case containing sessions 0-44 only without treating a
caller-selected digest, guard, or seal as source attestation. Application-owned
contracts bind the experiment, strategy, source configuration, unapplied cost policy, split policy
and plan, pre-holdout identities, and five cutoffs. The core independently reproduces all selections
with `Decimal`; vectorbt floats never enter evidence. The application-owned port is transport-only:
`execute(case_bytes: bytes) -> bytes`. No live case, callback, evaluator, or engine object crosses
it. The ordinary in-process adapter strictly reconstructs that bounded case, imports vectorbt only
at the outward edge, evaluates only sessions 0-44 using deterministic local computation, and
returns strict canonical evidence bytes.
The application immediately copies each exact built-in byte result, independently revalidates
source and graph identity, strictly decodes canonical evidence, requires two distinct
byte-identical runs, and requires exact core `Decimal` parity. Missing, oversized, malformed, or
noncanonical output, a wrong case digest, incomplete cells, nondeterminism, or core mismatch fails
closed.

Vectorbt and its transitive imports are trusted optional in-process dependency code. Eagerly loaded
provider, network, messaging, scheduler, or portfolio modules—and interfaces made available by
those modules—do not by themselves expand application authority. The application-owned builder,
service, port, and adapter neither invoke nor expose external provider acquisition, network/browser
access, credential reads, messaging, scheduling, external account or portfolio access, brokers,
execution, holdout release, or strategy recommendation/promotion. Deterministic local vectorbt
backtest or portfolio simulation over the supplied sealed pre-holdout bytes is permitted research
computation and grants none of those external authorities. This ordinary in-process trust boundary
is not OS containment; malicious or compromised dependency behavior is outside this slice. The
dependency remains pinned, optional, reviewable, and removable without changing the core.

This slice adds no application-owned provider, result metric, profitability claim, recommendation,
broker, order, execution, credential, network, browser, messaging, scheduler, external-account, or
holdout-release surface.

The approved Milestone 7 Slice 1 adds a replaceable outward local C# LEAN adapter. Its application
case builder accepts only the revalidated, digest-bound `PreHoldoutResearchValidation` projection
covering sessions 0-54. The builder exports no holdout observation, seal, commitment, request, or
release authority. It preserves `bbb` only as audit identity/membership/critical-conflict evidence
and exports no `bbb` bar or action. The independent implementation compares six canonical scans,
then permits only the fixed final synthetic cohort to pass through local event models for evidence.
An immutable approved case digest rejects self-consistent transport substitution, and the adapter
binds execution to the repository project and rejects Python.NET runtime artifacts before launch.
Two byte-canonical executions must match. `MATCH`, `MISMATCH`, and `ENGINE_ERROR` are evidence
statuses only; none can recommend or promote a strategy. This slice adds no provider, account,
credential, broker connection, live operation, real-data acquisition, or execution authority.

The active Milestone 7 Slice 2 adds application-owned, provider-neutral request/artifact and availability-evidence ports plus a standard-library outward Massive adapter. The adapter alone owns the fixed HTTPS host, allowlisted GET endpoints and queries, pagination, credential-safe Bearer construction, strict response screening, immutable raw/manifest translation, finite retries, and semantic probe translation. Its verified TLS context uses Python's default trust anchors when present and otherwise loads the host-maintained `/etc/ssl/cert.pem`; an empty or unreadable fallback fails closed before transport. Provider payloads remain private outside Git.

Every invocation acquires one PID-bound reentrant exclusive OS lock at the external root and creates a new UUID generation beneath `generations/`. It never enumerates, parses, adopts, resumes, migrates, repairs, or deletes any prior generation. Startup or control-write failure aborts the new generation; interrupted, ambiguous, malformed, or failed generations remain inert forever. Current-generation typed targets validate the generation, request, semantic label, sequence, canonical path, and content hash. Only a fully successful current-process probe atomically publishes its typed `final-summary.json`.

A failed pending probe transaction first retains the existing generic reason digest and permanent
`DIRTY`/tombstone invalidation. A separate immutable, tombstone-digest-bound evidence record may
retain only one provider-neutral allowlisted failure class and an optional exact integer HTTP
status from 100 through 599. Missing legacy or failed diagnostic publication reports `UNKNOWN`;
none of this evidence can retry, resume, adopt, publish a final summary, enter empirical scope, or
grant downstream research or trading authority.

A post-probe empirical acquisition failure uses a separate current-run diagnostic contract rather
than extending the probe diagnostic or its checkpoint phase. The frozen diagnostic contains exact
built-in `str` class/phase/operation fields and an exact built-in `int | None` HTTP status. One
application `_EmpiricalFailureClosureCoordinator` owns the raw exception, opaque operation
identity, application reservation failure, durable tombstone command, generation-abort command,
`OPEN`/`CLOSING`/`CLOSED` state, post-`CLOSED` classifier decision, and destruction of raw
traceback/cause/context references. No receipt, token, vault, owner slot, caller-supplied closure
handle, or reconstructed capability exists.

The mandatory order is raw capture, application reservation failure, durable scope consumption,
generic tombstone creation, exact scope revalidation, exact tombstone revalidation, failed-
generation abort, and only then the coordinator's private `CLOSED` assignment. The Massive-specific
classifier is a stateless leaf invoked only afterward with the raw exception and opaque operation
identity; it has no closure state or durable authority and returns only the four safe primitives.
The durable tombstone and abort ports are command-only and return no closure evidence. A failed
mandatory stage destroys pending raw state, never invokes classification, and reports canonical
all-`UNKNOWN`; a classifier or output anomaly after `CLOSED` preserves closure without repeating
tombstone or abort work and reports all-`UNKNOWN`. No post-probe diagnostic is durable or
recoverable and it supplies no retry, recovery, adoption, holdout, scientific, provider,
recommendation, or trading authority. Trusted in-process coordinator private memory is inside the
M7 trust boundary; debugger writes, monkey-patching, hostile `object.__setattr__`, native-memory
corruption, and already-compromised in-process code require process isolation and are out of scope.

Provider-checkpoint schema 12 uses a detached immutable prepared transition and one exact-head,
metadata-only guarded CAS. Accumulated provider-content, semantic-graph, deadline, and filesystem
validation finishes before the final window. That window may compare only the owning process and
generation, exact one-shot module issuance, clean authority head/count, exact prior checkpoint,
cached relevant raw/manifest receipt and file bindings, and bounded root/journal/directory
identities and non-journal entry sets. The exact durable expected-head receipt and bounded
deadline-head/horizon targets are reopened by prepared fingerprint/content digest before publishing
`DIRTY`, the checkpoint, one unchanged-format receipt, and clean control. Those predecessor inodes
are retained through the boundary that consumes them; a post-preparation same-inode mutation or
name substitution fails before clean authority can survive. Raw/manifest pins remain metadata-only.
The intentionally replaced guard and prior checkpoint receive immediate descriptor-bound content
re-hashing against their frozen expected digests plus stable `fstat` verification of their
detached old inodes before the transaction advances; raw and manifest pins remain metadata-only.
Postcommit verification is limited to the new objects and retained descriptors. Schema 11 and older generations remain
inert; no migration, resume, adoption, or reconstruction authority exists.

The current process uses a non-resetting monotonic deadline, finite bounded timeout, and a fresh 12.5-second startup cooldown. The verified direct-parent directory inode is the stable OS lock domain; only after acquiring it does the process open and verify the named external root and start the outer lease's fresh monotonic cooldown. Nested operations do not reset that cooldown, and the root descriptor anchors private writes. Replacing either the marker file or the external-root pathname cannot create a second compliant lock domain. Wall time never grants pacing credit: equal wall timestamps still require the full monotonic interval. Restart cannot reset a prior generation deadline or elapsed duration because no restart-resume path exists; a later process begins a distinct generation and its own new authority window. A forked child rejects an inherited client and must create a fresh client after independently acquiring the parent-anchored lock.

The frozen 500-session XNYS horizon, current-generation checkpoint prefix, immutable artifacts, and exact metrics remain usable only inside that invocation. Raw and manifest decoding still independently validates exact Massive provenance, source/reference, request/content identity, path, status, type, temporal equality, and quality evidence. The mandatory probe and empirical selector share one request-and-validation contract for complete, bounded, dated XNYS common-stock membership. Ranking requires at least 50 active XNYS common stocks with unique tickers and valid unique stable provider identities; missing identity evidence is deterministically excluded and fully accounted, while malformed, conflicting, or scope-drift evidence fails closed. SPY is fetched through a separate exact dated detail request, must prove active ARCX ETF identity semantics, and remains benchmark-only on the unchanged XNYS evaluation calendar. Neither ticker text nor price, liquidity, performance, strategy, or holdout evidence can create identity eligibility. The probe also establishes inactive stable identity, unadjusted minutes including the pinned early close, actions, ticker events, calendar compatibility, and request/byte/time/disk estimates before bulk acquisition. Minute evidence retains the provider's sparse qualifying-trade semantics: timestamps must be ascending, unique, minute-aligned, and classifiable by the authoritative frozen local XNYS window, while missing intervals remain missing and same-session premarket and after-hours bars never become regular-session observations. Its conservative bulk projection applies a dense regular-session floor, preserves observed extended-hours density, and sizes pagination from projected returned bars. Inactive continuity examines exactly five deterministic, uniquely tickered, horizon-bounded candidates through five fixed checkpointed session-0 detail requests and accepts only exact equality of a provider-format, check-digit-valid, ticker-distinct stable identity. Ticker-event capability uses a separate deterministic witness for the public SQ-to-XYZ change effective 2025-01-21: an exact date-scoped XNYS/CS detail must first supply its validated stable provider identifier, and only that stable identity may address the following ticker-events request. The returned timeline may include pre-horizon history and current XYZ, but it must contain the exact in-horizon transition and distinct consistent historical SQ evidence. Symbol text and auxiliary issuer or share-class agreement never substitute for stable identity. An earlier post-ARCX generation passed its complete same-generation probe and completed selection, then stopped at the first selected ticker-events response. The subsequent post-envelope generation passed its own probe but stopped before selection because its revised acquisition contract retained the prior versioned private-root source identity. Neither generation reached pre-holdout evaluation, holdout release, or science. Both generations and their probe authority are inert; every future empirical process must pass its own fresh probe before downstream admission. The source-contract version may advance only with an independently approved engineering change, and the same version plus equal horizon remains permanently non-retryable.

A later v2 generation passed its fresh probe and selection, then failed before science because a
strictly pre-session-0 event's ticker text differed from exact dated membership for the same stable
identity. Exact membership now owns the session-0 ticker; earlier events are validated history
only, an exact-session-0 event must agree, and later events through session 499 remain strict
stable-identity-bound, canonical, ordered, unique, non-no-op transitions. Event text cannot
exclude, replace, or rerank the frozen cohort. Source-contract v3 has one scope for this approved
repair. Source-contract v4 receives one scope for the code-only diagnostic repair; v1/v2/v3 remain
inert and the same v4 horizon cannot be retried. Source-contract v5 alone admits the selected
ticker-events locator correction: the selected stable provider identity remains authoritative, the
session-0 ticker is only a fallback locator after an exact initial HTTP 404 whose
transport-observed final destination exactly matches the canonical original stable-identity
request and zero accepted stable-identity pages, and the
returned identity must exactly match before raw admission. Versions v1 through v4 remain inert and
the same v5 horizon cannot be retried.

One adapter-owned projection converts the complete private common-stock membership and SPY
benchmark evidence before either probe summaries or empirical selection cross inward. It maps the
private policy and exclusion vocabulary to exact neutral constants, derives deterministic opaque
`sid-v1-<sha256>` identities, emits neutral semantic projection digests, and retains only a typed
opaque source-provenance binding in domain evidence. The exact provider identity is available only
through the adapter-private reverse map used for later outward requests. Selection, bundle,
holdout, and LEAN codecs require the neutral ID syntax and reject their prior schema versions.

The deferred code path begins only behind a distinct provider-neutral bulk port whose outward
implementation must verify the complete probe `PASS` in its own current generation; ordinary
plans, reports, manifests, and receipts cannot manufacture that admission. Immutable bounded
checkpoints bind the complete private bundle. Framework-independent `Decimal` logic owns the
session-19 top-50, exact two-fold/six-case selection, Slice-1 portfolio and core-cost model,
performance equations, corporate-action ordering, fill/round-trip reconciliation, pre-holdout
gates, and immutable commitment. A separate private ledger owns the atomic configuration-
independent one-time release of sessions 405-499 after purge 400-404 and exposes no reset or
replacement. A byte-only local LEAN port returns complete model-specific evidence twice;
decision/event/accounting reconciliation may `MATCH` even when the two specified cost models
produce different P/L, but any unexplained event is `MISMATCH`. `WATCH`/`REJECT` are
non-promotional evidence with trading permanently disabled. No empirical path ran in the code-
only implementation.

Ticker-event acquisition addresses the separate public capability witness by the exact stable
identifier obtained from its fixed effective-date detail only after the provider-specific
12-character ASCII syntax and terminal check digit validate and it differs from the ticker.
Pending and completed checkpoint validation recomputes that detail predecessor and rejects
historically reusable symbol text, a different stable identity, or substitution of the inactive
continuity winner.

## Ownership boundaries

| Component | Owns | Must not own |
|---|---|---|
| Custom trading core | Domain logic, data-quality rules, strategy definitions, score methodology, experiments, recommendations, risk policy, and journals | Provider credentials or interface-specific state |
| Data ingestion and normalization | Immutable raw artifacts, provenance, versioned normalized observations, and quality findings | Trading decisions or silent conflict resolution |
| Public-signal source adapters | Typed acquisition from approved public-figure, government, company, filing, and press-release sources | Canonical truth, strategy scoring, alerts without provenance, or order initiation |
| Signal intelligence and retrieval | Document chunks, embeddings, metadata filters, reranking, entity resolution, event clusters, source reputation, historical analogs, and lead ranking | Authoritative facts, strategy promotion, risk decisions, or execution |
| Research Scout | Evidence about repositories, models, datasets, papers, MCP servers, frameworks, and APIs, classified as `TEST`, `WATCH`, or `REJECT` | Automatic installation, merge, deployment, or strategy promotion |
| Direct providers and OpenBB adapters | Provider-specific acquisition and translation | Canonical truth, point-in-time policy, or strategy logic |
| vectorbt integration | Fast hypothesis screening and parameter sensitivity research | Strategy promotion, final validation, risk, or execution |
| Independent LEAN validation | Event-driven reimplementation with realistic sessions, fills, fees, and portfolio state | Canonical strategy source or production execution |
| Scoring and recommendation services | Versioned scorecards, calibration evidence, abstention, and explainable decisions | Broker state or risk overrides |
| Deterministic risk service | Final allow/reject decisions under versioned account, exposure, loss, session, and product limits | LLM-generated exceptions |
| Broker gateway | Typed broker translation, account/order reads, previews, reconciliation, and later restricted submission | Strategy, scoring, or risk policy |
| Webull | External account, acknowledged-order, and fill state | Internal intent, strategy, or risk logic |
| External UI and future interfaces | Optional research, chat, scheduling, Telegram, and presentation | Source-of-truth data, final validation, risk, or unrestricted execution |
| Hermes | Optional future general conversational interface | Duplicate scheduling/memory ownership or financial authority |
| n8n | Optional future workflow visibility, retries, and approval transport | Strategy calculations, risk rules, or direct financial authority |

## Layering and dependency direction

The initial implementation is a modular monolith with explicit ports and adapters:

```text
interfaces -> application use cases -> domain core
                     |                    ^
                     v                    |
                 typed ports <------ external adapters
```

- The domain core depends only on the Python standard library wherever practical.
- Application services coordinate domain behavior and typed ports.
- Normalized-observation persistence ports return complete histories visible under the five
  knowledge cutoffs only. Economic-effective filtering and revision-topology selection remain
  domain responsibilities, so an adapter cannot hide a visible branch by prefiltering versions.
  Exact observation retrieval uses lineage, observation, and version identity. Conflict-status
  ports return complete five-cutoff-visible histories, which snapshot construction requires
  explicitly before the domain selects current conflict state. Every normalized provenance link
  carries immutable raw availability and recording evidence, and domain construction prevents an
  observation, identity assignment, or relationship from backdating knowledge ahead of any
  contributing raw artifact.
- Milestone 1B and 2 application ports describe persistence and source-boundary needs in domain
  language; they do not implement provider, broker, or execution concerns. The Milestone 2
  filesystem adapter stores bytes only and never becomes a metadata database. It flushes each
  newly created or concurrently observed content-directory entry where supported, then publishes a
  fsynced temporary file through an atomic same-directory hard link. Every successful writer
  independently fsyncs every directory from the configured root's parent through the content
  shard, verifies exact stored bytes (not only digest and length) when observing an existing
  target, fsyncs the shard again after publication and temporary cleanup, and fails closed on
  filesystems without the required hard-link capability.
- Provider, storage, model, research-engine, broker, and interface adapters depend inward on ports;
  inward layers do not import them.
- A typed internal research API may be introduced only when a milestone has multiple clients.
- Process, database, or host separation is introduced in response to concurrency or financial
  isolation needs, not preemptively.
- Milestone 3 DuckDB and Parquet use is local-only immutable-snapshot persistence behind a
  replaceable adapter. It binds a manifest to canonical complete input content and rejects a
  distinct second input, identity mismatch, corrupt artifact, or manifest-count mismatch. It cannot
  establish source entitlement, revise provenance, select a conflict winner, or connect to a
  provider.

## Future signal pipeline and storage

Milestone 2 owns the generic ingestion and provenance foundation: typed source ports, immutable raw
capture where legally permitted, availability timestamps, content identity, normalization, revision
and quality/conflict handling, and canonical point-in-time snapshots. Source-specific public-signal
acquisition is later work and must reuse that foundation rather than embedding source behavior in
the core.

The future research pipeline is:

```text
source discovery
-> raw capture and provenance
-> semantic retrieval
-> entity/ticker mapping
-> market confirmation
-> strategy-specific scoring
-> backtest evidence
-> risk filtering
-> actionable or abstaining recommendation
```

Retrieval is a research aid, not an authority boundary. Once PostgreSQL exists, PostgreSQL with
`pgvector` is the preferred initial embedding store so transactional metadata and vector search
remain together. A separate vector database requires reproducible benchmarks showing that the
simpler design fails a documented scale, latency, recall, or operational requirement.

## Staged financial boundary

The allowed capability expands only through an explicitly approved milestone:

1. Historical research and deterministic simulations.
2. Live shadow recommendations with no broker submission.
3. Broker sandbox/read-only account awareness.
4. Order preview with no placement.
5. Small-capital manual approval behind deterministic risk and reconciliation.
6. Future strategy-specific restricted automation after independent evidence and review.

An earlier stage cannot call a later-stage capability. In particular, research interfaces and LLMs
never receive an unrestricted broker client.

## Permanent invariants

- The custom core remains framework-independent and replaceable at every external edge.
- Financially sensitive calculations and risk decisions are deterministic and tested.
- LLM confidence is not a substitute for empirical calibration.
- `WAIT` and `NO_TRADE` are valid and expected outcomes.
- Data is point-in-time correct, provenance-bearing, revision-aware, and session-aware.
- A strategy cannot be promoted solely from vectorbt, external UI tools, one model, or one dataset.
- Live execution remains absent until a later milestone explicitly adds and validates it.
- All recommendations, decisions, previews, approvals, orders, and fills are eventually journaled.

## Future deployment boundary

- Local V1 remains easy to run on a development machine.
- A notify-only VPS may run research, monitoring, and Telegram, but not unrestricted execution.
- Before automated capital is at risk, research and execution run as separate minimal processes and
  preferably separate hosts.
- The execution environment excludes general shell, browser, notebook, agent, and arbitrary MCP
  tools.
