# Product Deliverables by Milestone

This roadmap translates engineering milestones into user-visible results. Milestone completion is
software evidence, not a profitability claim. Dates, providers, budgets, and live-capital limits
remain explicit decisions at their designated gates.

This document is the canonical user-visible milestone map. The original
[initial project notes](archive/initial-project-context.md) is contextual background and must not define a competing
sequence; `docs/TOOLS_AND_COSTS.md` uses the milestone numbers defined here.

Individual requirements, their durable statuses, and future-work dispositions are recorded in the
[requirements ledger](requirements/ledger.toml). That ledger cannot alter this roadmap's names,
ordering, outcomes, or safety boundaries.

## Milestone map

| Milestone | User-visible result | Safety boundary |
|---|---|---|
| **1A - Repository governance and scaffold** | A reproducible, documented Python project that future agents can change consistently | No market data, scanner, recommendation, broker, API, or execution code |
| **1B - Core domain foundation** | Stable internal vocabulary for instruments, time/provenance, experiments, score dimensions, recommendations, journals, and non-executable proposals | Models and ports only; no provider or broker adapter |
| **2 - Instrument, time, and generic raw-data/provenance foundation** | Completed generic foundation for versioned identity, five-cutoff point-in-time semantics, raw capture/provenance, revision/conflict preservation, canonical snapshots, SHA-256 content identity, quality, and typed ports | Generic foundation only; no source-specific public-signal adapter, scraper, market scanner, or live decision |
| **3 - Historical equities and first scanner** | Auditable historical US stock/ETF data with calendars, symbol history, corporate actions, quality/provenance, plus the first reproducible momentum/relative-volume scanner and baseline backtest | One evaluated market-data provider; historical research only; results labeled experimental |
| **4 - Earnings calendar, company documents, SEC/IR, newswire, public-signals, insider, and congressional source acquisition** | BMO/AMC calendar and typed acquisition from SEC/IR/company documents, approved newswires, permitted public-figure/government sources, corporate-insider filings, and House/Senate disclosures | Official APIs/feeds first; compliant scraper or isolated Playwright only when necessary; source content creates research/alerts only and never initiates an order |
| **5 - Earnings extraction, normalization, mapping, and recommendations** | Earnings/public-signal extraction, normalization, entity/sector/policy/ticker mapping, scoring, and explainable recommendations with abstention | Decisions separate direction, tradeability, liquidity, event risk, insider/congressional dimensions, and data quality |
| **6 - vectorbt, research intake, walk-forward testing, and Scout evaluation** | Approved local-only slices: provider evaluation/replay contract foundation, saved-event delay replay, framework-independent research-validation core, and optional vectorbt parameter-sensitivity screening; later M6 work remains `TEST`/`WATCH`/`REJECT` Scout evaluations | The slices perform no provider activation, acquisition, subscription, raw-data retention, empirical provider verification, fill simulation, performance claim, holdout release from screening, or trading action; vectorbt is never installed automatically and cannot promote a strategy |
| **7 - Independent LEAN validation** | Slice 1 provides pinned local synthetic LEAN comparison. Active Slice 2 includes the private probe boundary and the provider-neutral deferred bulk, walk-forward, holdout, and real-data LEAN code path. The first V4 process stopped in its mandatory probe because framework Python had no default TLS trust anchors; it received no HTTP status or bytes and reserved no empirical scope. A standard-library transport repair loads the host-maintained CA bundle only when default trust is empty. The V5 source contract corrects only the ticker-events locator fallback. Scientific evaluation remains unperformed. | Provider data and results remain private/local; each empirical generation must pass its own header-only probe before bulk work. Generic acquisition tombstones are the only durable failure authority, empirical diagnostics are four-field current-process inert evidence only, V1-V4 remain inert, and one-time holdout release plus `MATCH`/`WATCH`/`REJECT` cannot recommend, promote, trade, or authorize production use. |
| **8 - Equities-first local shadow V1** | Private local research interface plus live local equities day-trade/swing recommendations and a complete outcome journal | Equities first; no order submission; uncalibrated or poor-quality cases abstain |
| **9 - Options intelligence** | Expected move, IV/RV, skew/term structure, Greeks, liquidity, payoff, break-even, max-loss, and defined-risk proposal preparation tied to an underlying thesis | Deterministic calculations; no naked options or unrestricted 0DTE |
| **10 - External UI evaluation** | Controlled evaluation of replaceable conversational research, dashboard, scheduling, and alert interfaces backed by the custom core | Pinned isolated candidates; no broker credentials, risk authority, or automatic adoption |
| **11 - Webull sandbox/read-only/order preview** | Read-only account/position awareness and typed order previews from the official adapter | Dedicated sandbox/read-only/preview permissions; no placement |
| **12 - Notify-only VPS, Telegram, PostgreSQL, and durable jobs** | Always-on scanner and source monitors, Telegram alerts, PostgreSQL-backed durable jobs, backups, monitoring, and restart recovery | Notify-only; no unrestricted broker execution; least-privilege service/database credentials |
| **13 - Extended shadow testing and calibration** | Longer live evidence, calibrated confidence buckets, abstention analysis, and degradation monitoring | Drift or weak evidence demotes a strategy to shadow/`WAIT` |
| **14 - Small-capital manual approval** | Tightly limited manual approval after exact preview, risk decision, reconciliation, and kill-switch exercises | Explicit small limits; every payload change invalidates approval |
| **Future restricted automation** | Strategy-specific automation only after independent validation and small live testing | Separate execution service/host; no general LLM or agent authority |

## Approved future signal workstreams

These are roadmap requirements, not Milestone 1B scope or permission to add dependencies. Detailed
semantics live in the [core model contracts](data-contracts/core-models.md), system ownership and
pipeline live in [system boundaries](architecture/system-boundaries.md), and acquisition controls
live in the [threat model](threat-model/research-and-execution.md).

### Public signals and breaking news

Milestone 2 creates only generic source-adapter contracts plus provenance, timestamp, identity,
raw-capture, quality, and deduplication foundations. Milestone 3 creates the historical-equities
pipeline and first scanner. Source-specific public-signal acquisition begins no earlier than
Milestone 4 and covers:

- Truth Social and other permitted public-figure sources.
- White House and other government announcements.
- Company investor-relations pages and feeds.
- SEC EDGAR filings and exhibits.
- PR Newswire, Business Wire, and GlobeNewswire.
- Corporate-insider filings and House and Senate disclosures.

Every source uses a replaceable typed adapter. Official documented APIs or feeds are preferred; a
compliant HTTP scraper or isolated Playwright worker is a source-specific fallback only when
necessary. The workstream preserves raw content where permitted, provenance and acquisition
timestamps, syndicated-release deduplication, entity/sector/policy/ticker mappings, and explicit
quality/conflict findings. Milestone 5 performs extraction, normalization, entity/ticker mapping,
scoring, and recommendations. External statements may trigger research and alerts only.

### Insider and congressional signals

Milestone 4 introduces acquisition of SEC Forms 3, 4, and 5; Form 144; Schedules 13D and 13G;
House and Senate periodic transaction reports; spouse/dependent transactions; committee/policy
relevance; and optional slower institutional 13F data. Milestone 5 performs normalization, mapping,
and scoring. The pipeline must model disclosure lag and never make information historically usable
before its defensible disclosure availability.

Corporate-insider and congressional activity remain separately visible, horizon-specific score
dimensions. The feature is research evidence, not blind copy trading.

### Milestone 5 implemented contract boundary

The local Milestone 5 implementation uses only fictitious synthetic EQUITY documents to exercise
attributable extraction and normalization, exact evidence spans, effective-dated mapping outcomes,
estimate surprises, guidance, reaction states, actionability, timing/expiry, and deterministic
ranking. Every non-actionable, unresolved, contradictory, stale, expired, missing, or
insufficient-quality case is retained as an explainable `WAIT` or `NO_TRADE` outcome.

It includes an application-owned typed LLM-router protocol for untrusted candidate extraction,
classification, evidence mapping, and escalated reasoning only. The documented DeepSeek V4 Flash
and OpenAI GPT-5.6 aliases remain inactive: no provider adapter, import, network call, credential,
or environment lookup is present. Router output cannot directly set a score, rank,
recommendation, risk decision, order, or execution state.

The local ranking result is a structured input for later dashboards, backtests, alerts, options
analysis, and scanners. It performs none of those activities and makes no profitability claim.

### Milestone 6 implemented local contract slices

The first local M6 slice is the provider evaluation and replay contract foundation. It compares the
labels Alpaca Free, FMP Basic, SEC EDGAR, and issuer IR only through typed local metadata. Each
label declares only the capabilities applicable to a supplied local configuration; the composite
contract requires every generic role to be covered by applicable evidence across the four labels.
No label is an approved provider, source connection, entitlement, subscription, coverage claim, or
retained provider dataset, and this slice contains no empirical provider verification.

The deterministic replay requires all five knowledge cutoffs and retains unknown, unavailable,
unprovenanced, unentitled, or late material as an exclusion. Local documentation and synthetic
metadata may exercise only contract validity. Structurally complete sourced-evidence metadata can
report its evidence-completeness outcome, but source-specific authorization is deferred under
`REQ-PROVIDER-006`, so every current provider, replay, and composite `production_usable` outcome
fails closed. The synthetic temporal-cutoff regression is local metadata rather than a claim about
an issuer, security, price, earnings event, market outcome, or profitability. This slice
intentionally does not implement vectorbt, data ingestion, walk-forward tests, holdouts, Scout
discovery, or any recommendation, order, broker, or execution behavior.

The second local slice implements `REQ-VALIDATION-001` as a trading-disabled saved-event delay
replay. It reports only eligible fictitious reference observations at the exact deterministic
1/5/15/30/60-second offsets and versioned one-side cost estimates. Each replay retains an explicit
event as-of, replay as-of, all five independent knowledge cutoffs, immutable revision lineage, and
every late, unknown, unavailable, conflicted, incomplete, or superseded exclusion. A later visible
correction can change a later replay selection but cannot mutate or rewrite an earlier immutable
result. Versioned configuration, code, data snapshot, and cost assumptions produce a canonical
manifest and reproducible SHA-256 digests. This report is not a fill, round trip, P&L, performance,
or profitability calculation and introduces no vectorbt, provider, recommendation, order, broker,
execution, or external-I/O surface.

The third local slice implements `REQ-RESEARCH-001` as a framework-independent,
trading-disabled research-validation core. Canonical intake binds stable experiment, strategy, and
instrument identities to exact snapshot, configuration, code, data, `Decimal` cost, split-policy,
five-cutoff, and UTC creation evidence. The existing 65-session fixture yields two deterministic
expanding train/purge/validation/embargo folds, a separate holdout purge, and a sealed final ten-
session holdout. Pre-holdout results retain a digest-bound complete point-in-time snapshot
projection with no holdout observations. Release recomputes and matches the complete fingerprint,
prepared audit unit, and seal, then atomically claims a configuration-independent raw holdout
identity before returning a complete holdout audit unit. The following bounded `REQ-RESEARCH-003`
slice adds optional local vectorbt 1.1.0 screening. It
exports only sessions 0-44 from the sealed pre-holdout result, evaluates folds 30-34 and 40-44,
and compares the exact six-case momentum/RVOL grid against independent core `Decimal` selections.
Before commitment registration, the full source is validated only transiently; a frozen candidate
binds an authority-owned sessions 0-54 clone, a separate returned preparation, an independent
outward commitment, and scalar full-source attestation. Installed state contains no source object
or canonical bytes with sessions 55-64, and a separate identity anchor rejects coherent
replacement. Exact acceptance is followed only by non-validating authority installation. One
application-owned byte-only port keeps vectorbt behind an ordinary replaceable outward adapter. A
strict 128 KiB canonical case contains sessions 0-44 only; each 64 KiB-bounded evidence result is
immediately copied and revalidated. Two separately built cases and two adapter runs must be
byte-identical and match the framework-independent core's authoritative `Decimal` evidence.
Evidence contains only stable IDs, integer counts, and canonical digests. Costs are identity-bound
but not applied. The engine case cannot access sessions 45-64; the slice cannot release a holdout,
promote a strategy, activate a provider, or expose return, fill, profitability, broker, order, or
execution behavior. Vectorbt is a trusted optional in-process research dependency: eager transitive
module imports and dependency interface availability are accepted, while application-owned code
does not invoke or expose provider acquisition, network/browser access, credentials, messaging,
scheduling, external accounts or portfolios, brokers, execution, holdout release, or strategy
recommendation/promotion. Deterministic local vectorbt simulation is research computation only and
grants no external authority. The boundary claims no OS containment; malicious or compromised
dependency behavior is outside this slice.

### Signal intelligence and retrieval

After document provenance and the Milestone 12 PostgreSQL deployment exist, a future layer may add
chunking, embeddings, vector retrieval, metadata filtering, reranking, entity resolution, event
clustering, source reputation, historical analog retrieval, and lead ranking. PostgreSQL with
`pgvector` is the initial preference; a separate vector database requires benchmark evidence.

### Research Scout

At Milestone 6, after reproducible experiment and security-review gates exist, a research-only
Scout may evaluate GitHub repositories, Hugging Face models/datasets, MCP servers,
quantitative-finance papers, `awesome-systematic-trading`, Papers With Backtest, agent frameworks,
and broker/data APIs. Each discovery is `TEST`, `WATCH`, or `REJECT`; discovery never installs,
merges, deploys, or promotes a strategy automatically.

## Decision and trade-plan presentation

When the relevant milestones exist, each candidate or recommendation must clearly present:

- Strategy family and day-trade or swing horizon.
- Decision: `LONG`, `SHORT_CANDIDATE`, `HOLD`, `REDUCE`, `EXIT`, `WAIT`, or
  `NO_TRADE`.
- Evidence for and against, catalyst, uncertainty, and data-quality warnings.
- Entry trigger or zone, invalidation level, target assumptions, and exit/time-stop policy.
- Configured budget class and proposed maximum loss rather than only share count.
- Model, strategy, data, calibration, and cost-assumption versions.

Day-trading and swing-trading budgets are separate configuration inputs. They are not selected by
an LLM and are not hard-coded before the user approves capital and risk constraints.

## Delivery principles

- Deliver the smallest independently testable result at each milestone.
- Preserve failed experiments and abstentions as evidence.
- Keep interfaces replaceable; dashboards, chatbots, and alert transports consume core outputs.
- Keep broker awareness and order previews separate from submission.
- Keep discovery and semantic retrieval separate from factual validation and strategy promotion.
- Do not move to a financially broader milestone until its prerequisite evidence and safety gates
  have passed.
