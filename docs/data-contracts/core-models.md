# Core Model Contracts

**Status:** Architecture contract; Milestones 1B and 2 foundational models completed, with
Milestone 3 immutable historical-market research, Milestone 4 public-signal acquisition, and
Milestone 5 synthetic earnings-recommendation contracts plus the local-only Milestone 6 provider
evaluation/replay foundation, trading-disabled saved-event delay replay, framework-independent
research-validation core, Milestone 7 Slice 1 independent validation, and the active Slice 2
private acquisition/probe contracts completed locally.

## Purpose

This document defines the minimum semantics future domain types must preserve. It prevents provider
schemas, Pydantic transport models, databases, broker payloads, or agent frameworks from becoming
the permanent domain model.

Implementation boundaries are governed by
[ADR 0003](../decisions/0003-domain-model-boundaries.md): permanent internal domain objects use
frozen, slotted standard-library dataclasses; Pydantic v2 is reserved for configuration and
external boundaries.

## Shared value objects and entities

Milestone 1B implements the first independently tested group:

- Stable internal identifiers and lightweight instrument references with asset-class vocabulary.
- Currency, money, price, quantity, and percentage values.
- Time roles and explicit time-quality vocabulary plus lightweight provenance and evidence
  references.
- Strategy specifications, data-snapshot references, experiment manifests, independent score
  dimensions, recommendations, abstention reasons, non-executable trade proposals, and journal
  entries.
- Narrow application-owned persistence protocols for experiments, recommendations, and journals.

These are internal domain contracts, not transport schemas, persistence records, provider models,
or broker commands. Milestone 2 additionally defines effective-dated issuer, listing, venue,
symbol-history, and external-identifier assignments. Each assignment has an immutable assignment
identity, effective-time range, provenance, revision linkage, and independent knowledge timeline;
resolvers return an explicit conflict rather than selecting overlapping mappings. Milestone 2 work
also defines raw source-artifact metadata and immutable SHA-256 content identity; normalized-
observation provenance, revisions, conflicts, quality findings, and point-in-time selection;
separate source-availability, local-ingestion, revision-availability, normalized-parsing, and
recording cutoffs; canonical immutable snapshot manifests; and typed source and persistence ports.
Milestone 3 adds frozen, slotted `TradingSession`, `DailyBar`, `CorporateAction`,
`UniverseMembership`, `HistoricalDatasetManifest`, `HistoricalSnapshot`, `ScannerCandidate`, and
`BacktestResult` contracts. Daily bars require strict `Decimal` OHLC values, a non-negative integer
volume, stable instrument/session identity, immutable raw provenance, quality, declared price
basis, revision, and independent point-in-time knowledge evidence. A scanner/backtest consumes a
complete immutable snapshot, including actions, memberships, identity assignments, and retained
critical conflicts; it cannot accept bare bars that omit known uncertainty. The scanner and
baseline simulation remain deterministic, research-only application services rather than domain
authority for a recommendation or order.
Later milestones introduce, in bounded groups:

- Contract multipliers and financial periods.
- Provider mappings and source-specific normalized data beyond the locally retained M3 sample.
- Earnings events, estimates, releases, guidance, KPIs, and source citations.
- Calibration records, deterministic risk decisions, approvals, broker orders, fills, and
  reconciliation results.

Milestone 1B proposals express research intent only. They cannot represent a broker payload,
approval, risk override, or executable order.

Financial values use decimal or integer representations with explicit currency, unit, scale, and
rounding policy. Binary floating-point values are not accepted at authoritative financial
boundaries. Milestone 5 estimate-surprise subtraction and relative division retain `Decimal`
results calculated with precision 28 and `ROUND_HALF_EVEN`, independent of the caller's ambient
decimal context.

## Decision vocabulary

Internal recommendations use unambiguous actions:

- `LONG`
- `SHORT_CANDIDATE`
- `HOLD`
- `REDUCE`
- `EXIT`
- `WAIT`
- `NO_TRADE`

`SELL` is not an internal action because it can ambiguously mean reducing a long position, exiting,
or opening a short. `SHORT_CANDIDATE` is research output, not authorization to short.

Every recommendation includes an explicit intraday-reaction, multi-session-swing, or
longer-horizon-research decision horizon; its compatible trading horizon; complete five-cutoff
evidence context at the decision `as_of`; and a closed-open validity window. A recommendation
cannot cite evidence that is unavailable under any cutoff, use naive timestamps, mix incompatible
horizons, or remain actionable after expiry. Day-trading and swing-trading budgets are separate,
configurable risk inputs rather than constants embedded in strategy code.

## Point-in-time timestamps

All persisted timestamps are timezone-aware. UTC is canonical while original source timezone and
raw timestamp text are retained when material.

| Field | Meaning |
|---|---|
| `source_event_at` | When the economic or market event occurred |
| `source_published_at` | When the original publisher released the information |
| `first_seen_at` | Earliest defensible time the system or an identified upstream feed observed the item |
| `provider_received_at` | When the provider says it received or indexed the source |
| `available_at` | Earliest defensible time the observation was available through that feed |
| `ingested_at` | When AI Trading Lab durably acquired the artifact |
| `parsed_at` | When a parser produced the identified normalized version |
| `alerted_at` | When an alert was emitted, if any; never a substitute for availability |
| `effective_at` | Economic validity time, which may precede publication |
| `revision_at` | When a revision or restatement became available |
| `recorded_at` | When the internal record was durably written |
| `decision_at` | Time at which a historical or live decision was evaluated |

A point-in-time query has a separate economic-effective instant and five independent knowledge
cutoffs: source availability, local ingestion, revision availability, normalized parsing, and
recording. A historical decision at time `T` may use only information satisfying every applicable
knowledge cutoff. An earlier economic effective date never makes unpublished information
historically available. If source availability is unknown, the system uses its own ingestion time
and marks the inference rather than backdating the data.

## Provenance and revisions

Every normalized observation must be traceable to immutable raw content where legally permitted.
Required provenance includes provider identity and an inert source reference with no URI userinfo
or authority-bearing parameter. The complete reference is repeatedly percent-decoded; every query
parameter name is retained and scanned even when it has no ``=`` value, while assigned fragments
(``=`` or a sensitive name followed by ``:``), URI path-matrix parameters, and nested redirect URIs
are also inspected structurally. Nested authority must not contain user information after
detection-only WHATWG special-scheme slash/backslash normalization. All Unicode control characters
introduced by any decoding layer are rejected before URI inspection.
Parameter names are case-folded and normalized across camel/acronym, digit, and separator
boundaries. Exact sensitive words, numeric-suffixed forms, conservative lowercase sensitive-prefix
and sensitive-suffix compounds, and narrowly recognized key compounds are rejected without
treating every raw ``key`` substring as a credential. Bare fragment labels remain inert labels
rather than credential parameters. Provenance also names
exact raw-artifact content identities, schema/serialization/normalizer versions, timestamps, and
quality status. For the generic Milestone 2 contract, `normalizer_version` identifies the complete
deterministic parse-and-normalize implementation; a separate parser identity is deferred until a
real source-specific boundary needs independently versioned parsing. A normalized record names
every contributing raw artifact together with immutable raw source-availability, local-ingestion,
and metadata-recording evidence. A normalized observation, identity assignment, or relationship
cannot claim any corresponding knowledge fact earlier than any contributing artifact; it never
relies on a mutable provider response or an implicit "latest" payload.

- Provider disagreements are preserved as conflicts; values are not silently overwritten.
- Originals, corrections, restatements, and retractions create new linked versions. A revision
  collection with a missing predecessor, cycle, branch, duplicate version, or other malformed
  topology is preserved as an unresolved conflict rather than arbitrarily selected.
- Every evidence-bearing record enforces source availability at or before revision availability,
  and revision availability at or before recording. This construction-time causality check covers
  observations, conflict statuses and evidence, snapshot members, identity assignments, and
  relationships.
- Historical topology checks operate only on the subgraph satisfying all five knowledge cutoffs;
  full stored-history validation remains a separate integrity audit. Economic-effective filtering is
  applied afterward and independently.
- Observation persistence queries accept only the five knowledge cutoffs and must return every
  visible immutable version. Adapters cannot apply economic-effective filtering or select revision
  winners; domain selectors validate the complete returned topology before applying effective time.
  Exact retrieval is qualified by lineage, observation, and version identity so reused observation
  identifiers cannot return an arbitrary revision.
- Public point-in-time observation selection always returns its conflict-bearing result object;
  callers cannot accidentally discard visible revision conflicts through a tuple-only convenience
  surface.
- Observation-conflict persistence ports likewise return complete status-version histories under
  the five knowledge cutoffs. Snapshot construction requires those histories explicitly, then the
  domain selects the visible unresolved or resolved status; omission is never an optional default.
- Non-original records are never independently eligible: selection validates the complete
  query-visible collection first. Snapshot members, topology conflicts, and conflict-status
  versions are re-derived from supplied histories even during direct construction or
  deserialization.
- Observation-conflict evidence names exact immutable lineage, observation, and version identities.
  Every referenced version must satisfy all five snapshot cutoffs, while later status revisions
  cannot rewrite the evidence or detail captured by an earlier snapshot. An unresolved conflict
  suppresses only the selected version matching that exact triple, not a later version that reuses
  an observation identity.
- Public identity resolvers accept complete assignment histories across all typed assignment
  families, then validate family homogeneity before producing zero, one, or canonical conflict. A
  malformed history is relevant to a resolver only when a knowledge-visible version both matches
  the resolver key and is economically effective at the query instant; expired corruption cannot
  block a valid current mapping.
- Security-to-issuer cardinality treats ``SecurityEndpoint -> IssuerEndpoint`` ``ISSUED_BY`` and
  ``IssuerEndpoint -> SecurityEndpoint`` ``ISSUES`` assertions equivalently. Zero applicable
  records yields no match, one yields the exact record, and simultaneous records yield a canonical
  conflict without inferring reverse edges or traversing a graph.
- Synthetic scanner/backtest bars declare unadjusted prices; corporate actions and versioned
  adjustment factors remain separate. Externally supplied prices with unverified adjustment status
  are preserved for checksum/parser coverage but are quality-restricted and cannot become an
  unadjusted scanner/backtest basis without authoritative action evidence.
- Instrument identity is stable across ticker changes.
- Universe membership is effective-dated to control survivorship bias.
- Market-session classification uses an exchange-calendar version, not hard-coded clock ranges.

## Milestone 4 public-signal contracts

A public-signal artifact preserves exact immutable raw content only where legally and
contractually permitted. Otherwise it preserves immutable metadata, inert source reference,
content hash, byte length, retention-terms version, retrieval evidence, and quality. It identifies
its typed source adapter, publisher/source identity, source URL or stable source reference, and
content hash. Its timeline distinguishes
`source_published_at`, `first_seen_at`, `ingested_at`, `parsed_at`, and `alerted_at`; missing or
inferred times carry an explicit quality status.

Source attribution, permitted hosts, retention, and policy evidence are selected from an immutable
predeclared source-policy set at the boundary; they are never asserted by a payload caller. Until
external entitlement or permission evidence is recorded, named external sources are
metadata-only and disabled, while exact-byte retention is available only to an explicitly
synthetic local fixture policy. A known `source_published_at` is a lower bound on claimed source
availability.

Normalized public events retain links to every contributing artifact and include:

- Syndication and deduplication identity so the same release from a company site, PR Newswire,
  Business Wire, GlobeNewswire, or another carrier is not treated as independent corroboration.
- Effective-dated entity, sector, policy, and ticker mappings with mapping confidence and version.
- Source-quality, contradiction, correction, and unresolved-conflict flags.
- Parser, extraction, normalization, entity-resolution, and event-clustering versions.

Public statements and releases are research evidence only. Their contracts can create research
leads and alerts, but cannot represent an order proposal, approval, or broker command.

M4 estimate, calendar, and disclosure histories retain every immutable version visible under the
five independent knowledge cutoffs; they do not re-query a mutable latest value for historical
use. Calendar-event, transaction, disclosure, and filing-acceptance facts each use a distinct
typed timestamp role and preserve timestamp quality plus original text/timezone evidence. Local
processing, first-seen, and alert timestamps cannot substitute for those source facts or establish
public availability. Every calendar and disclosure version has separate stable record, lineage,
and revision identities. Point-in-time selection returns an explicit unresolved topology conflict
for a missing predecessor, cycle, branch, duplicate version identity, or other malformed history,
rather than silently selecting a record. Estimate provenance must retain the complete raw-artifact
reference bound to its document; a reused raw-artifact identity must agree on all reference facts.
Every present estimate Decimal is finite, and the visible revision subgraph must retain each
non-original version's visible predecessor.

## Future insider and congressional disclosure contracts

SEC Forms 3, 4, and 5; Form 144; Schedules 13D and 13G; House and Senate periodic transaction
reports; spouse/dependent transactions; and optional, slower institutional 13F observations use a
shared disclosure envelope. It must preserve:

- Transaction date, disclosure date, `first_seen_at`, and derived disclosure lag.
- Transaction type, beneficial-ownership change, filer role, reported value or value range, and
  source provenance.
- Effective-dated entity/ticker mapping plus committee and policy relevance when applicable.
- Form/report type, amendment or revision linkage, quality/conflict status, and the original
  disclosed precision; a reported range is never converted into invented precision.

Historical selection cannot use a disclosure before its defensible public availability. An event's
transaction date does not make a later disclosure available earlier. Scoring is horizon-specific
and evidence-driven; these records are not instructions for blind copy trading.

Corporate-insider and congressional signals remain visible, independent score dimensions with
their own provenance, horizon, uncertainty, and calibration evidence. A composite presentation
may summarize them but must not erase either dimension.

## Milestone 5 earnings and recommendation contracts

Every normalized earnings, guidance, cash-flow, valuation, positioning, sector-context,
corporate-insider, and congressional fact has a frozen evidence object containing immutable
retained raw-document bytes, exact UTF-8 start/end offsets, exact source text, and a lightweight
provenance reference that exactly matches that document's raw provenance, source, and source
reference. Its whole normalized semantic assertion—kind, metric, fiscal period, value/precision,
unit, missing state, and uncertainty—is bound together to one exact immutable assertion span;
separately occurring tokens cannot be fused into a fact. Its normalized provenance binds every
fact and mapping span's raw artifact, and its revision, quality, missing-value reason, uncertainty,
effective-dated identity outcome, sector, and policy context remain visible. An exact mapping
retains typed symbol output and a complete, point-in-time-visible issuer-to-listing-to-symbol
assignment chain. A no-match or conflict mapping cannot attach a guessed instrument, issuer,
listing, or symbol identity.

Estimate surprise is calculated only when canonical actual and estimate selections are comparable
under the same retained five-cutoff query. Both absolute subtraction and relative division use the
same explicit local `Decimal` policy (precision 28, `ROUND_HALF_EVEN`) rather than the caller's
ambient context. Each selection structurally retains its complete revision history, visible graph,
and terminal result; a calculated surprise retains those selections rather than caller-supplied
facts. No caller-supplied eligibility flag can make a late, ineffective, missing, stale, corrected,
or conflicted mapping comparable. Missing, retracted, or conflicted histories retain an abstaining
state rather than a replacement value. Reaction assessment is a deterministic state machine with
`candidate`, `confirmed`, `invalidated`, and `unresolved` states. A confirmed assessment retains a
valid contiguous candidate-to-confirmation transition proof, and actionability/ranking depend on
that exact proof rather than a caller-provided confirmed enum. Actionability deterministically
evaluates attainable entry, liquidity, spread, borrow for short candidates, expected slippage,
consumed move, quality, staleness, conflicts, missing evidence, and reaction state; zero liquidity
always fails closed and policy minimum liquidity is strictly positive. Its evidence is cited in and
validated against the same complete recommendation five-cutoff/as-of context. Each timing record
is bound to an exact immutable document span, not merely a reusable evidence reference, and cannot
predate its raw artifact's source availability, ingestion, or recording. Actionability outcomes
retain their inputs and policy and must reproduce the deterministic action and reasons. A failed
gate yields an explainable `WAIT` or `NO_TRADE`.

`RESEARCH_STRENGTH` is separate from direction, tradeability, liquidity, event risk, data quality,
corporate-insider, and congressional dimensions. Insider and congressional dimensions remain
independently visible and are never an instruction to trade. Every score component and every
recommendation supporting/counter citation retains an exact immutable span and artifact identity,
not only an `EvidenceRef`; a context cannot substitute an alternate document that reuses a
lightweight reference. A versioned ranking policy orders eligible candidates lexicographically by
explicit raw dimensions, retains every component and policy version, uses stable candidate identity
only as a tie-breaker, and records all exclusions. It does not create a composite profit probability
or certainty claim.

A non-abstaining Milestone 5 recommendation must retain an independent `DimensionScore` for
direction, tradeability, liquidity, event risk, corporate-insider, congressional, and data quality.
This is a recommendation safety gate rather than a generic `Scorecard` invariant: earlier consumers
may retain partial scorecards while collecting evidence. The recommendation service must convert a
partial scorecard to an explicit missing-dimension `WAIT`, and ranking must exclude it regardless of
which subset of dimensions a ranking policy orders.

The application LLM router protocol covers structured extraction, classification, evidence mapping,
and escalated reasoning. All outputs are untrusted strings with exact source spans. A request cannot
predate a span's source availability, local ingestion, or raw-metadata recording, and every request
or candidate span must retain an artifact whose quality is `ACCEPTED`. Deterministic validation
repeats those quality checks and must accept, reject, or abstain before later normalization; no
router output can set an action, decision, score, ranking, recommendation, risk decision, order,
or execution state. The documented routing aliases remain inactive in Milestone 5.

## Milestone 6 provider evaluation and replay contract foundation

The first M6 slice is the provider evaluation and replay contract foundation, not an acquisition,
activation, or empirical-testing boundary. It uses frozen, slotted standard-library domain
dataclasses for a fixed local comparison set of Alpaca Free, FMP Basic, SEC EDGAR, and issuer IR
labels. Each evaluation explicitly declares only the generic capabilities applicable to its local
configuration, rather than requiring every label to carry every capability. A composite outcome
requires every generic role to be covered by applicable evidence across the four labels.

Local documentation metadata and local synthetic replay records can establish contract validity
only. They must never establish a provider or composite empirical-verification or production-usable
outcome. Structurally complete sourced-evidence metadata requires an explicit provenance reference,
entitlement basis, observed timestamp, complete `KnowledgeTimeline`, revision, and an explicit
`supported`, `unknown`, or `unavailable` state. It exposes evidence completeness only; it does not
assert that a provider was empirically tested. Because the source-specific authorization required by
deferred `REQ-PROVIDER-006` is absent, every current provider, replay, and composite
`production_usable` outcome is false. Unknown, unavailable, late, provenance-incomplete, or
entitlement-incomplete evidence is never upgraded by a default. A metadata-only replay record holds
no provider response, document bytes, market value, estimate, price, recommendation, or performance
result. The synthetic temporal-cutoff regression uses no real issuer fact and demonstrates only
that a material local metadata record after the cutoff remains excluded.

The application use case only coordinates these pure local contracts. It has no port or operation
for a provider request, network client, browser, credential, environment lookup, account,
subscription, raw-data store, recommendation, order, or execution path. Future provider adapters
must remain outward implementations behind an explicitly approved boundary and cannot replace this
point-in-time or fail-closed policy.

## Milestone 6 saved-event delay replay

The second local M6 slice uses frozen, slotted standard-library domain dataclasses and a pure
application service to report reference observations at exactly 1, 5, 15, 30, and 60 seconds after
a saved fictitious event. The required offsets are complete, unique, and ordered; each reference
timestamp equals the explicit event as-of plus its delay. A replay also carries a separate explicit
replay as-of and all five independent `KnowledgeCutoffs`, each of which must be no later than the
replay as-of.

Every delay retains one complete immutable `ObservationLineageId` chain whose revisions use
`RevisionMetadata` and immediate predecessor links. Only the terminal point-in-time-visible
`AVAILABLE` revision can be eligible. Later corrections are new versions: a later replay may select
a visible correction, while the earlier frozen result and digest remain unchanged. Late records are
retained with a separate exclusion for each failed knowledge cutoff or replay as-of. `UNKNOWN`,
`UNAVAILABLE`, `CONFLICTED`, and `INCOMPLETE` states and superseded visible revisions are also
retained with explicit reasons. A query-visible non-original revision whose complete predecessor
chain is not visible receives the explicit `missing_visible_predecessor` exclusion; no excluded
revision receives a cost estimate. The public history selector also fails closed for an incomplete
history: every supplied non-original whose named predecessor or complete chain is absent or
query-invisible retains that exclusion rather than relying on tuple position. If any such
disconnected revision is itself query-visible, the complete affected visible lineage also receives
`revision_topology_conflict` before terminal selection, so another later revision cannot remain
eligible merely because it names a visible original. A query-visible branch, duplicate child
identity, cycle, multiple originals, or other non-linear topology likewise gives every affected
visible revision that topology exclusion before any terminal revision is considered.

Eligible references use finite, positive `Decimal` values. A versioned one-side cost policy uses a
local precision-28, `ROUND_HALF_EVEN` decimal context to derive finite proportional, fixed, and
total costs. The canonical manifest binds `ExperimentId`, event identity, event/replay as-ofs,
five cutoffs, the exact delay tuple, `DataSnapshotRef`/data version, configuration version, code
version, cost-assumption version, and trading-disabled state. Canonical JSON and SHA-256 manifest
and result digests are deterministic and normalize insignificant decimal scale. Snapshot
`created_at` remains audit metadata outside identity, consistent with the existing snapshot
contract. A separate structural audit seal binds `created_at` and all other nested manifest content
without changing canonical experiment identity or its digest. Each offset retains a frozen, slotted
selection context that binds the relevant manifest and complete delay history to a captured content
digest. Decisions and offset-level eligibility, reference, and cost accessors revalidate that
binding plus the exact derived exclusions and cost immediately before returning, so hostile
mutation cannot turn a late, unknown, or forged revision into an eligible value. The selection
context captures the exact authoritative manifest object as well as its complete structural
content, and a decision's public cost accessor revalidates the complete selection gate before
returning its privately retained estimate.
The containing result also retains its manifest, reference set, and offsets behind validating
public properties. It binds the exact original manifest, reference-set, and offsets identities plus
their complete structural content at construction. Result-to-offset, eligible-reference, cost, and
canonicalization access fails closed if those bindings are replaced, coordinated with another
valid result, or mutated in place.
Every result-owned selection context, decision, and offset additionally shares one private frozen,
slotted parent integrity guard. The guard captures the exact original reference-observation,
selection-context, decision, cost-estimate, and relevant tuple identities in addition to the
structural digests, without recursively invoking child validation. A retained child alias therefore
cannot expose eligibility, a reference, or a cost after the authoritative parent graph changes,
while directly constructed standalone domain records continue to use their local validation gate.

This replay is reference/cost evidence only. It has no transaction, position, round-trip, P&L,
performance, profitability, recommendation, order, broker, execution, provider, payload, network,
browser, credential, environment, or subscription contract.

## Milestone 6 research-validation core

The third local M6 slice adds frozen, slotted standard-library contracts for canonical
`ConfigurationParameter`/`CanonicalConfiguration`, versioned `ResearchCostPolicy`,
`WalkForwardSplitPolicy` and deterministic partition plans, `ResearchExperimentIntake`, exact
`ResearchValidationBinding`, `HoldoutSeal`, and fingerprint-bound `HoldoutReleaseRequest`.
Authoritative configuration scalars are type-tagged strings, booleans, built-in integers, or finite
`Decimal` values; binary floats are rejected. Cost values are finite non-negative `Decimal` values
with an explicit version and currency.

Intake preserves stable `ExperimentId`, `StrategyRef`, and canonically ordered `InstrumentId`
values; exact data, code, configuration, cost, and split versions; canonical snapshot identity;
all five independent `KnowledgeCutoffs`; a UTC-aware creation timestamp; and mandatory
`trading_enabled=False`. Purge and embargo each cover at least the label horizon, later expanding
training excludes the prior embargo, and the untouched holdout is the final contiguous range after
its own purge. The application-owned pre-holdout result retains a complete point-in-time
`HistoricalSnapshot` projection whose digest binds sessions, complete visible bar/action/membership
revision histories, identities, and conflict state while excluding holdout sessions, bars, and actions.
Holdout release revalidates every fingerprint input and prepared audit-unit byte before an
application-owned ledger atomically claims the stable raw holdout identity. Configuration and
experiment fingerprints do not change that identity, so tuning cannot disguise a second release.
These are research-isolation contracts, not a backtest result, performance claim, strategy
promotion, or execution authority.

## Milestone 6 optional vectorbt screening

`ScreeningConfiguration` fixes a 20-session momentum/RVOL lookback, the three `Decimal` momentum
thresholds `0`, `0.05`, and `0.10`, the two `Decimal` RVOL thresholds `1` and `1.25`, and the
existing $5 close and $10,000,000 trailing median-dollar-volume gates. The Cartesian product is
exactly six canonical configurations. `ParameterScreeningCase` binds stable experiment and
strategy identity; source configuration; versioned but unapplied `ResearchCostPolicy`; split
policy and exact plan; pre-holdout identity and digest; all five knowledge cutoffs; and only
sessions 0-44. The sealed preparation retains only its exact digest-bound sessions 0-54
`HistoricalSnapshot` projection. The fixed application-owned issuance authority remains outside
the prepared object. Before commitment registration, preflight exact-validates and canonicalizes
the complete 65-session caller source transiently, then derives only immutable scalar full-source
attestation fields. It independently reconstructs (A) the authority-only canonical sessions 0-54
snapshot, (B) the returned `PreHoldoutResearchValidation` graph, and (C) the outward
`HoldoutReleaseCommitment`; A/B/C share no identity-bearing value object or non-empty tuple shell
with caller inputs or each other. Neither the candidate nor installed screening authority retains
a complete source `HistoricalSnapshot` or canonical bytes containing sessions 55-64. Commitment
registration must return exact built-in `True`; ledger mutation is confined to C, and installation
then consumes prevalidated A/B without serialization, caller rereads, or fallible content
validation. A separate authority identity anchor binds the exact live preparation, A, B's
projection, scalar attestation, and installed record. Direct construction, dataclass replacement,
coordinated equal-content substitution, installed-record replacement, and cross-preparation copies
are unissued. At the screening boundary the application reproduces every binding from A and the
scalar full-source attestation and requires B's projection identity and content to remain exact; a
recomputable digest, guard, or seal is not proof of origin. Its ten complete evaluation cells cover
fold sessions 30-34 and 40-44.

`ParameterScreeningCase` has a strict symmetric canonical ASCII-JSON codec. Decoding applies a
128 KiB cap before parsing, rejects duplicate or unexpected keys, floats, booleans in integer
positions, noncanonical integers/decimals/timestamps, oversized text and collections, and any
grid/session/cell deviation, then requires byte-identical canonical re-encoding.
`ScreeningCellEvidence` contains only configuration, fold, session, canonically ordered selected
`InstrumentId` values, their integer count, and a digest. `ScreeningSensitivityEvidence` contains
only integer all-grid intersection/union counts and a digest. Core `Decimal` logic independently
reproduces every selection; adapter floats cannot enter either contract. Every case/evidence and
nested container is an exact built-in tuple, with subclasses rejected before contents are read.
The application-owned port accepts and returns exact canonical built-in `bytes`; no live case,
callback, engine, or evaluator crosses it. The ordinary outward adapter strictly decodes the case,
imports vectorbt only at the adapter edge, performs deterministic local research computation, and
constructs one canonical evidence value.
The application verifies an exact built-in return and copies it immediately, retains the first
copy across the second run, revalidates the issued preparation and graph-disjoint cases, strictly
decodes and canonically re-encodes both results, and requires distinct allocations, byte equality,
the exact case digest, complete cells, and core `Decimal` parity.
No screening contract carries returns, fills, P&L, ratios, profitability, recommendations,
promotion, providers, network access, credentials, brokerage, orders, execution, or any holdout
release operation. Application-owned screening code invokes or exposes none of those capabilities,
nor messaging, scheduling, browser access, external accounts, or external portfolios. Vectorbt and
its transitive imports are trusted optional in-process dependency code, so eager transitive modules
and available dependency interfaces are not themselves contract surfaces. Deterministic local
vectorbt backtest or portfolio simulation over the supplied sealed pre-holdout bytes is permitted
without granting external account, broker, execution, promotion, or release authority. This is not
OS-level containment; malicious or compromised trusted dependency behavior is outside this slice.

## Milestone 7 Slice 1 independent-validation contracts

`IndependentValidationCase` is a digest-bound transport-neutral contract for exactly 55
pre-holdout sessions. It retains raw OHLCV, split/dividend facts, effective memberships, critical
exclusions, all six canonical expected scans, a single fixed execution plan, and explicit engine
configuration. The approved canonical transport digest binds every exported field to the exact
Slice 1 projection; deserialization rejects a self-consistent mutation even when it retains the
claimed snapshot identity. `IndependentEngineEvidence` retains sessions, independently calculated signals,
orders, fills, fees, slippage, cash, holdings, portfolio values, and an optional fail-closed blocked
reason. `IndependentValidationComparison` retains both run digests and mismatch/error evidence.
`ValidationStatus` is exactly `MATCH`, `MISMATCH`, or `ENGINE_ERROR`.

All financial values remain finite `Decimal` values in the Python domain and fixed 18-place
decimal strings on the canonical JSON boundary. Derived values use precision 28 and half-even
quantization. These contracts contain no recommendation, promotion, holdout-release, brokerage,
provider, or live-execution operation. The application case builder's exact input type is
`PreHoldoutResearchValidation`; a bare snapshot or released holdout is not an accepted input.
Before `MATCH`, the application reconstructs and reconciles each model-derived fill, slippage,
fee, cash transition, holding, exposure, and portfolio value from the approved case.

## Milestone 7 Slice 2 private acquisition and probe contracts

`HistoricalDataRequest` is a canonical GET-only value that accepts one relative API path and a
sorted secret-free query. It rejects authorities, fragments, userinfo, control characters, and
credential-bearing parameter names after repeated percent-decoding. The outward adapter accepts
only controlled relative endpoint shapes and endpoint-specific non-secret query names, rejects
authorization/userinfo material and short, nested, or wrapped reversible Base64 credential
encodings, and rejects the actual configured key in literal, repeatedly percent-encoded, nested
or whitespace-folded Base64, arbitrary-UTF-8-wrapped Base64, or JSON-escaped form, including
compositions and every reversible intermediate. Whitespace folding covers Unicode whitespace, not
only ASCII separators. Byte-, text-, and parsed-object
screening runs before pagination parsing, request identity, pending checkpoint, transport, raw
freeze, or private JSON persistence. Literal and encoded copies in untrusted response bodies are
rejected before raw freeze. Valid JSON scanning is confined to string keys and values, with
Base64 candidates no shorter than a possible encoding of the configured key; ordinary numeric
market-data fields are not credential candidates. Duplicate JSON keys and non-finite numbers fail
during that same pre-freeze parse. Only a secret-free request
identity can cross the boundary. `AcquiredArtifact` binds one exact
private raw response to its secret-free request ID,
content SHA-256, byte length, private relative path, acquisition time, successful status, and the
existing generic `RawArtifact` lineage contract. The raw artifact records provider source,
`ContentIdentity`, local ingestion/recording, and an explicit inferred source-availability quality
finding; it never invents provider publication time. `AcquiredPayload` revalidates exact bytes
before use, while reload also verifies every immutable manifest field.

`XnysSession` and `AcquisitionBudget` are frozen, slotted standard-library contracts. The versioned calendar yields exactly the latest 500 completed sessions with timezone-aware UTC boundaries, regular holidays, the 2025-01-09 closure, and pinned LEAN early-close evidence. The horizon is frozen inside the current generation before provider access.

Every invocation acquires one PID-bound reentrant exclusive OS lock at the external root and creates a fresh UUID generation beneath `generations/`. It never enumerates, parses, adopts, resumes, migrates, repairs, or deletes any prior generation. A forked child rejects the inherited client and must create a fresh client and generation after independently acquiring the lock.

The current generation has a non-resetting monotonic deadline, finite request/byte/time caps, and a fresh 12.5-second monotonic startup cooldown. A stricter budget can only shorten the current deadline. Equal wall timestamps and wall-clock advances grant no request permission. Restart cannot reset a prior deadline or elapsed duration because no prior generation can resume.

Current-generation typed publications validate exact generation, request ID, semantic label, sequence, canonical path, and content hash bindings. Horizon and immutable-manifest schema 3, provider-checkpoint schema 12, metrics schema 8, and probe-report schema 4 carry current-generation authority only; earlier versions cannot satisfy the prepared-transition contract. A schema-12 checkpoint is first built as detached canonical bytes and fully validates its accumulated artifact, semantic, deadline, and filesystem graph. Its frozen process-local transition then binds the exact PID/generation, prior checkpoint bytes/state/fingerprint, expected receipt head/count, relevant cached raw/manifest receipts and file fingerprints, request/artifact/content identities, deadline lineage, and candidate bytes/state. The final guarded CAS is metadata-only for raw and manifest descriptors while bounded control descriptors remain content-bound: it compares those exact bindings, publishes `DIRTY`, replaces the checkpoint, re-hashes the detached old clean guard and prior checkpoint against their frozen expected digests, appends one unchanged-format receipt, publishes clean control, and verifies only the new checkpoint, receipt, guard, and retained bounded descriptors. It never rereads provider bytes, replays receipt history, or reruns the semantic graph. Schema 11 and older generations remain inert with no migration, reconstruction, resume, or adoption path. Metrics schemas 1 through 7 are rejected on `schema_version` before any legacy field is read. The current-generation `DIRTY`/`RECEIPT` journal is atomic-write evidence, never restart or compatibility authority. The verified direct-parent directory inode is locked before the named external root is opened and verified, while private link/replace operations use the resulting root descriptor, `O_NOFOLLOW` walks, and parent-inode rechecks. Every outer lease starts its fresh monotonic cooldown after acquiring that stable lock, and nested operations do not reset it. Startup or control-write failure aborts the generation. Interrupted, ambiguous, malformed, or failed generations remain inert and publish no authoritative final summary. The generic writer reserves `final-summary.json` and normalized aliases, and only a fully successful current-process probe with complete checkpoint, artifact, check, horizon, and metrics bindings atomically publishes its typed final summary. Raw and manifest decoding independently validates the exact adapter-owned Massive provenance, source/reference, request/content identity, path, status, type, temporal equality, inferred availability, and quality finding.

The schema-12 prepared value is not portable authority. Only the exact module-issued object may be
consumed once by its creating PID/generation; copying, reconstruction, equal-content or
cross-preparation substitution, tampering, and replay fail closed. The retained bounded
root/state/probe/raw/manifest directory fingerprints and entry sets, plus the journal fingerprint,
must still match immediately before `DIRTY` publication.

The repaired selection-source schema v3 binds two distinct identity authorities before liquidity
ranking: a complete session-0 common-stock membership audit and a separate exact session-0 SPY
benchmark selection. The membership audit accounts for every row as eligible or identity-evidence
unavailable, requires at least 50 sorted unique eligible identities, and permits no observation
outside that set to enter ranking. Malformed or conflicting non-null identity evidence is rejected,
not excluded. The separate SPY record is benchmark-only, must be distinct from common-stock
identities, and is excluded from the selected 50. The shared outward membership contract is used by
both probe and empirical selection. Its dynamic bounded pages plus the separate benchmark request
produce an exact 393-request empirical projection; bytes and runtime remain current-probe evidence,
subject to the unchanged 500-request, 5-GiB, and 3-hour caps.

The duration model retains 18 guarded writes per request, four target files per request, 16 fixed
targets, and the historical 620-second/2,198-write/466-target calibration. It sums each new
request's exact post-addition target population using integer arithmetic rather than charging every
write against the final population. It still takes the maximum of linear-local and metadata-local
time, adds two complete target-verification passes at a 256 MiB/s floor, and cannot weaken the
authoritative runtime deadline. At the V5 393-request and 17-existing-request boundary, this is
exactly 6,168,528 modeled metadata checks and 3,734 metadata-local seconds.

One adapter-owned projection is the sole private-to-neutral conversion seam for both records. It
maps the exact private eligibility policy and missing-identity reason to stable neutral constants,
derives deterministic opaque `sid-v1-<sha256>` identities, converts the provider response kind to
neutral `security_kind`, and computes semantic digests only over neutral projected facts. A typed
opaque source-provenance digest preserves the private evidence binding without turning provider
request, row, or record representation into domain semantics. The adapter privately retains the
reverse neutral-ID-to-provider-ID map. Bundle and holdout source schemas v3 and real-data LEAN
case/evidence schemas v4 require the neutral ID syntax and reject their preceding versions.

Inactive/session-0 continuity uses a fixed five-candidate set ordered deterministically from strict
horizon-bounded inactive records with unique safe tickers and stable identities satisfying the exact
provider-specific 12-character uppercase ASCII syntax, constrained alphabet, terminal check digit,
and ticker inequality. Five
fixed, category-bound, checkpointed session-0 detail requests are part of the complete artifact
prefix and actual request/byte/time accounting. The first candidate whose detail remains active
XNYS/CS at session 0 and carries the exact same validated, ticker-distinct stable identity owns only
the inactive continuity witness. Ticker-event capability uses a separate fixed SQ-to-XYZ witness:
an exact 2025-01-21 date-scoped XNYS/CS detail supplies a validated, ticker-distinct stable provider identity
before the immediately following events request may be derived. Completed or pending checkpoint
authority recomputes each independent predecessor chain and rejects cross-witness substitution.
The events timeline accepts canonical pre-horizon history and current XYZ, rejects dates beyond
frozen authority and duplicate or conflicting transitions, and requires the exact in-horizon
2025-01-21 XYZ event plus distinct earlier SQ evidence. Ticker equality and auxiliary issuer or
share-class agreement are insufficient. Candidate-specific mismatches are skipped, while
exhaustion, missing identity,
malformed date/history, request/predecessor drift, or no exact stable-identity match fails closed.

The five-session sample uses four regular sessions followed by the latest qualifying pinned early close. The provider-neutral evidence carries one final locked current-generation metrics snapshot and conservative request/byte/duration/disk projections. Failed runs may expose verified in-memory progress or explicit null progress, but their retained bytes have no cross-process adoption authority. The empirical probe must pass every category before any bulk, selection, screening, holdout, or independent-engine work. The historical no-byte run and later authenticated HTTP 200/500-byte smoke do not satisfy that gate.

`ProbeFailureDiagnostic` is a frozen, slotted provider-neutral evidence value containing only one
closed allowlisted failure class and an optional exact built-in integer HTTP status from 100
through 599. Hostile or unknown constructed values reduce to `unexpected-internal-failure`
without retaining supplied detail. Pending-transaction failure publication keeps the generic
reason digest and permanent invalidation primary, then may add one immutable diagnostic sidecar
bound to the exact generic tombstone digest. A legacy tombstone or failed sidecar publication
reports `UNKNOWN` and cannot create retry, resume, adoption, final-summary, acquisition-scope,
holdout, downstream-validation, recommendation, or trading authority.

`EmpiricalFailureDiagnostic` is a separate frozen, slotted current-run post-probe value; it does not reuse or
extend `ProbeFailureDiagnostic` or `ProbeFailurePhase`. Its exact public fields are built-in
`failure_class: str`, `phase: str`, `operation: str`, and `http_status: int | None`. Separate
internal diagnostic enums remain non-authoritative projection tokens. Acquisition operation
identities have no closure authority. Empirical phases are `acquisition-control`, `selection`,
`selected-acquisition`, and canonical `UNKNOWN`; closed operations identify control, session-0
membership and benchmark, grouped liquidity, selection finalization, and selected calendar,
ticker-events, splits, dividends, minutes, and finalization. One application
`_EmpiricalFailureClosureCoordinator` owns the raw exception, opaque operation identity,
application reservation failure, durable commands, `OPEN`/`CLOSING`/`CLOSED` state, classifier
decision, and raw-reference destruction. Its exact transition is raw capture, application failure,
durable scope failure, generic tombstone creation, exact scope revalidation, exact tombstone
revalidation, failed-generation abort, `CLOSED`, then optional diagnostic classification.
`tombstone_acquisition(...) -> None` and `abort_failed_generation() -> None` accept and return no
closure evidence. No receipt, token, vault, owner slot, closure handle, or reconstructed capability
exists. The stateless Massive classifier receives only the raw exception and opaque operation
identity after `CLOSED`; it has no closure or durable authority and returns only the four canonical
primitive fields. The coordinator destroys raw traceback, cause, context, and reference state.
A failed mandatory pre-`CLOSED` stage, classifier anomaly, process loss, restart/recomposition,
repeated closure attempt, malformed diagnostic,
or evidence-boundary reconstruction failure becomes exactly all-`UNKNOWN` with `None` status. The
generic tombstone is the only durable failure authority; no post-probe `diagnostic.json`, diagnostic
claim/lease, serialization, migration, repair, replacement, recovery, or historical backfill exists.
The value supplies no retry, recovery, adoption,
acquisition, holdout, scientific, provider, recommendation, or trading authority.

### Milestone 7 Slice 2 deferred-validation contracts

The implemented post-probe contracts remain provider-neutral frozen, slotted standard-library
values. `SelectionAcquisitionPlan` and `SelectionAcquisitionReceipt` first bind exactly session-0
membership and the 20 grouped sessions 0-19 inputs. Only that terminal selection receipt may
derive `FrozenUniverse`; `BulkAcquisitionPlan` then binds exactly the selected 50 plus SPY minutes,
actions, ticker events, and calendar. Missing, extra, reordered, or premature selected-symbol
topology fails closed. `PrivateArtifactManifest`, `BulkCheckpoint`,
`PrivateBundleManifest`, and `BulkAcquisitionReceipt` bind one same-generation immutable private
bundle and its contiguous completed artifact prefix. These values are copyable evidence; only the
outward private port's own persisted current-generation probe state may admit bulk acquisition.
Application composition validates the exact typed 500-session horizon and derives the pre-I/O
reservation from its canonical calendar/session content plus fixed application-owned provider,
dataset-schema, topology, and private-root/source-contract identities. It excludes generation,
plan, service-object, and caller scalar identity, so alternate spellings and equal-horizon
reconstruction cannot re-key acquisition. Public acquired-bundle evidence contains a non-locating
manifest summary only; path-bearing artifact/checkpoint records remain private.
The exact composed live horizon generation and issued probe-summary digest are retained as a
separate private admission binding, not as scope-key material. The first acquisition plan must
match both before reservation or port I/O. Public boundary failures retain no private-ledger
traceback: path-bearing records, raw source bytes, and uninstalled preparations cannot be recovered
from exception frame locals.
The private-root source-contract identity is `m7-private-root-source-contract-v5`; v1 through v4
remain permanently inert, equal-horizon reuse under v5 remains prohibited, and no earlier
generation receives a diagnostic backfill.

Selected ticker-event acquisition first addresses the provider with the authoritative Composite
stable identity. Only an exact HTTP 404 whose transport-observed final response destination exactly
matches the canonical original stable-identity request, and which occurs before any accepted
stable-identity page, permits one retry using the exact session-0 ticker as a locator. The expected stable provider identity remains
separate from that locator and
must exactly match every accepted HTTP-200 result envelope before raw or manifest admission.
Missing, conflicting, mismatched, or ambiguous identity, any non-404 primary failure, any later-page
failure, and every fallback failure fail closed. An identity-bound `events=[]` is valid no-change
evidence; HTTP 404 and undocumented HTTP-200 status values are not empty-history evidence.

`FrozenUniverse` contains exactly 50 non-SPY stable identities selected at session 19 from complete
session 0-19 `LiquidityObservation` records. The core ranks median raw close-times-volume,
descending, with stable identity as tie-break. SPY has exactly one stable benchmark-only identity
whose complete authoritative selection record has the SPY ticker; `benchmark_only=True` without
that ticker evidence is rejected.
`RealDataWalkForwardFold` admits only train/purge/validation ranges
0-239/240-244/245-319 and 0-319/320-324/325-399, and configuration evidence contains the canonical
six-case momentum/RVOL grid.

`ExecutedFill` is long-only whole-share evidence for an authorized entry or exit event. Multiple
engine fills may represent one order only when all identity, session, event, side, and requested
quantity fields match and their quantities sum exactly to the request. A `PerformanceEvidence` is
output-only and exists only after replaying primitive orders, fills, quantities, prices, fees or
core costs, corporate actions, cash, holdings, and completed-session valuations. Caller-supplied
equity, notional, returns, turnover, round trips, drawdown, and gate values are non-authoritative
evidence. Every stable position must close completely at its scheduled exit and every completed
session close must have an unambiguous valuation for each holding.

Authoritative calculations and canonicalization use an explicit local precision 28,
`ROUND_HALF_EVEN` `Decimal` context invariant to hostile caller context and
`decimal.DefaultContext`, plus the Slice-1
portfolio controls: USD 100,000, allocation 0.19, maximum five positions, gross exposure 0.95, and
reserve 0.05. `calculate_core_performance` applies 0.0015 to cumulative entry-and-exit executed
notional, calculates net return, turnover, completed round trips, and close-sampled drawdown.
`spy_relative_return` implements the multiplicative relative-return equation. Corporate-action
contracts keep raw-price stable identity, order same-session splits before dividends, give ticker
changes no economic return, and reject unresolved delisting or cash-in-lieu economics. Within one
session, replay applies the canonical corporate-action sequence first, then scheduled entry/MOO
orders before exit/MOC orders; caller-controlled decision, order, and fill identifiers never set
economic chronology. A fractional split is reconciled only by one sourced same-session
cash-in-lieu record: whole shares are floored and cash equals the exact fractional post-split
quantity times its sourced per-share cash price. Missing, duplicate, or unpaired cash-in-lieu
evidence fails closed.
More than one split for the same stable identity in one session fails closed because action IDs are
not economic chronology and the source contract does not carry an independent same-type sequence.

`ConfigurationPerformance` accepts two fixed folds. Selection sorts by descending worst-fold
SPY-relative return, ascending aggregate fold turnover, then stable configuration ID. Its release
gate requires positive absolute and relative returns in both folds, at least 30 aggregate round
trips, and maximum drawdown no greater than 0.12. `PreHoldoutCommitment` binds dataset, bundle,
top-50, configuration, code, cost, split, fold, and configuration-independent raw-holdout
identities. Each fold also binds the exact private manifest/dataset, universe, ranges, versions,
primitive evidence, and authoritative derived-result digests. `HoldoutReleaseReceipt` admits only
ordinal one for sessions 405-499; an application-owned issuance authority requires exact live
preparation, commitment, and service identity. Public construction, copying, replacement, or
equal-content reconstruction is ineligible. The port owns the atomic one-time claim after purge
400-404 and exposes no reset or replacement.

Private pre-holdout corporate-action source records are restricted to sessions 0-399. Purge and
holdout records from sessions 400-499 cannot enter bundle or selection authority. After the
one-time release, every decoded action source is restricted to sessions 405-499 and must bind an
exact raw holdout artifact identity before any strategy or SPY portfolio reconstruction;
unexplained or unissued records force terminal rejection even when their instrument was not
traded.

`AcquiredPrivateBundle` and `PreHoldoutSelection` are constructor-disabled live application
preparations. The application privately installs the exact bundle/service graph and all twelve
independently rebuilt fold objects using weak-reference plus graph-disjoint scalar anchors. Exact
object identity and every bundle, dataset, checkpoint, manifest, universe, range, version,
primitive, and result digest must still match at release; portable domain values remain evidence.

`PortfolioPrimitiveEvidence` schema v3 binds an exact `STRATEGY` or `BENCHMARK` role, frozen
universe digest, and benchmark identity. Strategy event/accounting identities are restricted to
the issued top 50. Benchmark evidence is the exact frozen SPY only and requires a real same-window
entry-to-exit lifecycle plus one SPY close per completed session. Cash-only or substituted SPY is
invalid.

`RealDataLeanCase` and `RealDataLeanEvidence` use bounded canonical ASCII JSON bytes and exact
SHA-256 bindings. Evidence carries primitive decisions, orders, fills, fees, slippage, cash,
holdings, portfolio values, round trips, corporate actions, and close valuations. The application
independently reconstructs LEAN-model financial accounting and ignores claimed summary totals,
digests, or self-reconciliation booleans. Two result byte strings must be identical. `MATCH`
compares strategy and event
semantics, not cross-model P/L equality. `TerminalValidationEvidence` admits `WATCH` only when both
the core 15-bps result and LEAN IB-fee/VolumeShareSlippage result pass positive absolute/relative,
20-round-trip, 0.12-drawdown gates with complete `MATCH`; otherwise it admits only `REJECT`.
`trading_enabled` is permanently false.

Each v4 order carries base execution price, slippage reference price, and positive reference
volume. LEAN reconciliation independently applies the Slice-1 directional
`VolumeShareSlippageModel(0.025,0.1)` equation and `InteractiveBrokersFeeModel` min/max equation at
order level with precision-28 `ROUND_HALF_EVEN` and `1e-18` quantization. Reported fee/slippage
totals never feed the result and must exactly equal the derivation. Old/missing/extra schemas,
unexplained fills, reference substitution, or incomplete valuation/accounting evidence produces
`MISMATCH`. The complete preparation-to-receipt chain is revalidated before one atomic terminal
attempt; the only post-release outcomes are `WATCH` and `REJECT`.

## Future retrieval contracts

Document chunks remain traceable to immutable source artifacts and exact byte, page, section, or
other stable source spans. Embedding records identify the chunk/content hash, embedding model and
version, creation time, and permitted metadata filters. Retrieval results preserve query,
candidate, filter, similarity, reranker, entity-resolution, event-cluster, source-reputation,
historical-analog, and lead-ranking versions as applicable.

Retrieval rank is not factual confidence or a trading score. Any retrieved lead must pass source
validation, entity/ticker mapping, market confirmation, strategy-specific evidence, and the
ordinary abstention and risk gates.

## Scores, calibration, and abstention

Direction, tradeability, liquidity, event risk, options quality, data quality, research strength,
corporate-insider activity, and congressional activity remain separate dimensions. A composite
presentation must not erase them.

- Raw model output is not a calibrated probability.
- Calibration requires out-of-sample historical or shadow outcomes and versioned evidence.
- Missing, stale, contradictory, or low-quality critical data can force `WAIT` or `NO_TRADE`.
- Model disagreement is reported and may force abstention; it is not hidden by averaging.
- Score, feature, strategy, data, prompt/model, and calibrator versions are recorded.

## Ownership and serialization

- Domain dataclasses own business invariants and domain language.
- Pydantic schemas validate configuration, APIs, providers, and serialization adapters.
- Adapters perform explicit conversion; transport objects never leak into permanent domain logic.
- Database records and broker responses are persistence/integration representations, not domain
  entities.
- Serialization formats are versioned, canonical where hashes are required, and tested for lossless
  round trips.
- Snapshot `created_at` is validated audit metadata, deliberately excluded from manifest identity,
  `ImmutableDataSnapshot` equality/hashing, and `DataSnapshotRef` equality/hashing.

## Testing obligations

Each implemented model group includes tests for its construction invariants, timezone handling,
decimal semantics, immutability, equality/hash behavior where applicable, and invalid/unknown
states. Milestone 2 includes dedicated tests for all independent point-in-time cutoffs, effective
time, revision conflicts, correction/retraction visibility, conflict preservation, safe source
references, canonical snapshot manifests, content integrity, exact-content deduplication, and
concurrent/failure-injected filesystem publication. Financially sensitive calculations additionally
require boundary, property, and independently derived fixture tests.

The M6 provider evaluation and replay contract foundation additionally tests canonical candidate
coverage, provider-specific applicability, composite role eligibility, sourced-empirical metadata
requirements, separation of local contract validity from production eligibility, every five-cutoff
condition, retained exclusion reasons, and the synthetic temporal-cutoff regression.

The M6 saved-event delay replay additionally tests the exact delay order, event/replay as-of
binding, every independent cutoff, immutable linear revision histories, correction visibility,
retained unknown/unavailable/conflicted/incomplete/superseded exclusions, finite and ambient-context-
independent Decimal costs, canonical digests, trading-disabled state, and absence of transaction,
provider, network, or execution fields and operations.

The M6 research-validation core additionally tests canonical non-float configuration, versioned
finite `Decimal` costs, the exact 65-session walk-forward/purge/embargo/holdout partitions, all five
independent cutoffs, stable identities, UTC timestamps, complete snapshot/revision/conflict
retention without pre-release holdout observations, fingerprint-bound failure on every sealed input
change, frozen-object mutation rejection, one-time stable holdout claims, and mandatory
trading-disabled state.

The M7 Slice 1 boundary additionally tests the exact sessions 0-54 export, explicit audit-only
`bbb` exclusion, absence of all holdout/release capabilities, six schedules and 21-session raw
windows, scanner components and ranks, precision/quantization, canonical case/evidence round trips,
fixed final-cohort controls, actual LEAN model configuration, complete portfolio evidence,
two-run digest equality, engine-error/mismatch failure, locked dependencies, and absence of
provider, broker, account, credential, promotion, or live-operation surfaces.

The M7 Slice 2 probe boundary additionally tests secret-free host/path/query/request identities,
Bearer-header-only construction, URL/userinfo/fragment/redirect and reversible-credential rejection,
finite pacing boundaries, rate and retry bounds, immediate authorization failure, immutable
raw storage and full-manifest integrity reloading, generic raw provenance, nonsymlinked external
roots, bound-only concurrent recovery, sparse qualifying-trade minute semantics with explicit
same-session premarket/regular/after-hours classification and exact regular/early-close boundaries,
restart-frozen horizons and cumulative budgets, scope-bound
dated universe pagination, security-level inactive identity, exact minute/calendar and action/event
coverage, dense-floor conservative bulk estimates, safe blocker reporting, and absence of private
provider data in Git. Missing minute intervals remain absent observations: no validator,
normalizer, or later consumer may fabricate, forward-fill, or infer a zero-volume trade minute.
The boundary also tests every allowlisted failed-probe class through immutable tombstone-bound
evidence, exact HTTP-status bounds, hostile-value normalization, legacy `UNKNOWN`, diagnostic-
publication failure, structured CLI projection, and the absence of recovery, final-summary,
empirical, downstream, recommendation, or trading authority.
Post-probe coverage separately tests every empirical phase/operation pair, exact HTTP-status
bounds, identical byte-accounting with distinct provider/semantic/persistence classes, transport
versus local `OSError` provenance, the complete mandatory closure order, zero classifier calls at
every pre-`CLOSED` failpoint, exact scope/tombstone revalidation and abort, hostile-detail and
traceback destruction, generic-record-only failed scope, post-`CLOSED` classifier failure to
`UNKNOWN` without repeated closure, cross-coordinator isolation, four-field CLI projection, probe
compatibility, and an unchanged success path.
