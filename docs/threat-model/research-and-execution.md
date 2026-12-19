# Research and Execution Threat Model

**Status:** Baseline threat model

**Current implementation:** Completed local Milestone 3 historical-research contracts, static
license-evidenced sample, synthetic regression fixture, deterministic scanner, experimental
baseline backtest, Milestone 4 public-signal acquisition contracts/disabled adapters, and
Milestone 5 synthetic-only earnings/recommendation contracts with an inactive untrusted LLM-router
protocol, plus the local-only Milestone 6 foundations and the bounded Milestone 7 Slice 1
independent LEAN validator, plus the active Slice 2 private Massive acquisition/probe boundary. The
first v4 process failed in its mandatory probe because framework Python had no default TLS trust
anchors; it received no HTTP status or provider bytes, reserved no empirical scope, and reached no
scientific stage. The standard-library adapter now loads the host-maintained CA bundle only when
default trust is empty. Pre-holdout evaluation, holdout release, and real-data LEAN execution remain
unperformed, and no broker, trading, or execution surface exists.

## Assets to protect

- Broker credentials, account identifiers, balances, positions, orders, and fills.
- Market, earnings, options, and corporate-action data with provenance and licensing constraints.
- Strategy definitions, experiment evidence, recommendations, risk limits, approvals, and journals.
- Source code, CI credentials, model/provider keys, Telegram credentials, and deployment secrets.
- The integrity of point-in-time research and the user's ability to stop all new financial risk.

## Trust zones

1. **Untrusted external content:** filings, investor-relations pages, news, web pages, documents,
   model output, provider payloads, and user-submitted text.
2. **Research environment:** notebooks, scanners, LLMs, vectorbt, LEAN research, and replaceable
   interfaces. It may produce evidence and proposals but cannot authorize execution.
3. **Core services:** typed domain/application logic, provenance, scoring, recommendation, journal,
   and deterministic risk policy.
4. **Broker gateway:** later isolated read/preview and, much later, restricted submission adapter.
5. **External broker:** authoritative for acknowledged orders, positions, and fills; not authoritative
   for internal strategy or risk policy.

## Principal threats and required controls

| Threat | Impact | Required controls |
|---|---|---|
| Look-ahead, revised-data, or survivorship leakage | False research evidence | Independent source-availability, local-ingestion, revision-availability, parsing, and recording cutoffs; effective-dated identities; immutable canonical snapshots; sealed holdouts |
| Fabricated or poisoned market/event data | Invalid recommendations | Raw retention, provenance, provider identity, validation, conflicts, quarantines, abstention |
| Prompt injection in filings, posts, releases, or web content | Tool misuse or exfiltration | Treat all external content as inert data, isolate extraction, allowlist tools, forbid content-originated instructions |
| Prohibited or fragile acquisition | Legal, availability, or integrity failure | Prefer documented APIs/feeds; require source-specific compliance review; isolate and constrain HTTP/browser fallback |
| Syndicated, replayed, corrected, or conflicting public statements | False corroboration or duplicate alerts | Content hashes, release-family deduplication, correction links, source-quality/conflict flags, abstention |
| Public statement directly initiating an order | Unreviewed financial exposure from untrusted content | Public content may create research leads and alerts only; require market confirmation, strategy evidence, risk filtering, and ordinary approval gates |
| Automated adoption by the Research Scout | Supply-chain compromise or unvalidated strategy promotion | Classify discoveries as `TEST`, `WATCH`, or `REJECT`; prohibit automatic install, merge, deploy, or promotion |
| LLM numerical or confidence error | Incorrect financial decision | Deterministic calculations, calibrated evidence, typed schemas, independent tests, `WAIT` gates |
| Credential or account-data disclosure | Financial/security compromise | Secrets outside Git, least privilege, redaction, service-specific credentials, rotation, no secrets in prompts |
| Dependency, plugin, MCP, or model compromise | Code execution or data exfiltration | Pin and audit dependencies, isolated containers, minimal egress, staged adoption, removal switches |
| Independent engine receives holdout or authority-bearing state | Holdout leakage or unauthorized promotion | Exact `PreHoldoutResearchValidation` builder input, sessions 0-54 schema, prohibited-key rejection, no release/promotion operation, canonical case digest |
| Independent engine drifts or produces nondeterministic evidence | False validation confidence | Compare every scan field and two complete evidence SHA-256 digests; `MISMATCH`/`ENGINE_ERROR` fail closed |
| Optional vectorbt screening receives holdout data, floats, objects, credentials, or authority | Tuning contamination or misleading research evidence | Full source exists only during transient preflight; installed state is a scalar attestation plus graph-disjoint sessions 0-54 projections and an exact-identity anchor. The strict 128 KiB canonical case exports sessions 0-44 only across an application-owned byte port to an ordinary replaceable outward adapter. The application immediately copies exact bytes, strictly re-decodes, and requires two-run equality, exact digest, complete cells, and authoritative core Decimal parity. Application code invokes no external provider, network/browser, credential, messaging, scheduler, account/broker/execution, release, or promotion operation. |
| Duplicate/replayed order | Unintended exposure | Idempotency keys, unique constraints, exact proposal hashes, broker client IDs, reconciliation |
| Stale quote, calendar, or clock | Bad price/session decision | Freshness gates, exchange calendars, UTC-aware timestamps, monitored clock, fail closed |
| Unverified provider coverage, entitlement, provenance, timing, or rate limits | Unauthorized, incomplete, or hindsight-tainted research input | Local records may exercise contract validity only; future production eligibility requires applicable sourced empirical evidence, explicit provenance and entitlement basis, observed time, and five knowledge cutoffs |
| Credential leaks through provider URLs, request IDs, logs, errors, manifests, redirects, responses, or retries | Provider-account compromise and private-data exposure | Fixed HTTPS host, GET only, controlled relative paths, allowlisted non-secret query names, Bearer header only, recursive byte/text/object rejection of composed intermediate-percent, Unicode-whitespace-folded/nested Base64, UTF-8-wrapper, and JSON-escaped credentials before pagination parsing, identity/checkpoint, private JSON, and raw freeze; structural valid-JSON string scanning and key-length-bounded decoding avoid treating numeric market data as credentials, while duplicate keys/non-finite values fail before freeze; secret-free canonical request identity, redirect rejection, sanitized errors, immutable private manifests, finite >=12.5-second global pacing, finite bounded timeout/retries, immediate 401/403 stop, and no SDK or telemetry |
| Partial, drifting, fork-inherited, or oversized private acquisition | Mixed snapshots, silent replacement, concurrent writers, redirected writes, or local disk exhaustion | One PID-bound reentrant exclusive OS lock on the verified direct-parent directory inode spans each fresh UUID generation; it is acquired before the named external root is opened and verified, so neither marker replacement nor external-root rename/recreation creates a second compliant lock domain. Private publication walks from the verified root descriptor with `O_NOFOLLOW` and rechecks parent inodes. No process enumerates, parses, adopts, resumes, migrates, repairs, or deletes a prior generation. Startup or control-write failure aborts the new generation; interrupted, ambiguous, malformed, and failed generations remain inert. Typed targets bind exact generation, request, semantic label, sequence, canonical path, and hash. Each outer lease begins a fresh 12.5-second monotonic cooldown only after acquiring the parent lock; nested operations do not reset it, and wall timestamps, including equal timestamps, grant no request permission. Metrics schemas 1 through 7 are rejected before legacy field traversal. The generic writer cannot target the reserved final summary, and caller PASS fields cannot replace exact completed-probe authority. Raw/manifest lineage, request/byte/time/disk caps, fork rejection, and the mandatory pre-bulk semantic gate remain fail closed. |
| Ambiguous failed provider transaction | A provider rejection, transport fault, malformed response, or local persistence failure can otherwise collapse into one generic blocker and invite an unsafe semantic workaround | The explicit post-checkpoint pending interval binds every first nested invalidation to one generic immutable durable reason. After permanent `DIRTY`/tombstone invalidation, one detached immutable record may bind the exact tombstone digest to only a provider-neutral allowlisted failure class, optional exact integer HTTP status 100..599, and optional closed schema-12 checkpoint phase (`candidate-validation`, `precommit-cas`, `guarded-begin`, `checkpoint-publication`, `receipt-publication`, `clean-control-publication`, or `postcommit-verification`). Publication failure leaves invalidation permanent; missing legacy evidence reports `UNKNOWN`. Prohibit cause/context chaining, request/path/identity, ticker, payload/hash, credential, exception text/type, URL, filename, headers, query, request ID, private provider identity, and OS detail. The diagnostic never grants retry, recovery, generation adoption, endpoint substitution, final-summary publication, acquisition scope, gate bypass, downstream validation, provider capability, recommendation, or trading authority. |
| Ambiguous post-probe empirical acquisition failure | A post-probe HTTP, transport, semantic, accounting, or persistence failure could expose private details, be classified before durable closure, or be mistaken for retry/scientific authority | One application `_EmpiricalFailureClosureCoordinator` retains the raw exception and opaque operation identity and alone performs application reservation failure, durable scope failure, generic tombstone creation, exact scope and tombstone revalidation, failed-generation abort, and its private `CLOSED` assignment. Only after `CLOSED` may it invoke the stateless Massive classifier. Command-only durable ports return no closure evidence; no receipt, token, vault, owner slot, caller-supplied handle, copied capability, observer, or cross-component authority exists. Every pre-`CLOSED` failure destroys the raw state, invokes classification zero times, and reports all-`UNKNOWN`; classifier or output anomalies after `CLOSED` preserve closure and repeat no step. The four primitive current-run fields are non-durable and non-authoritative. Trusted in-process coordinator private state is inside this threat boundary; debugger writes, monkey-patching, hostile `object.__setattr__`, native-memory corruption, and already-compromised in-process code are outside it and require OS/process isolation. Diagnostic evidence grants no retry, recovery, adoption, holdout, scientific, provider, recommendation, or trading authority. |
| Delay replay uses late or revised references | Hindsight-tainted latency evidence | Exact delay timestamps, explicit event/replay as-ofs, five independent cutoffs, immutable revision lineages, retained exclusions, and reproducible manifests/digests |
| Broker or network partial failure | Unknown order/position state | Durable state machine, restart reconciliation, broker event/poll comparison, block new exposure |
| Operator approval mistake | Wrong account/order/risk | Preview, exact-payload approval with TTL, immutable audit record, conservative limits |
| Kill-switch or restart failure | Continued unintended risk | Persistent global/strategy switches, reconciliation-only startup, tested emergency playbooks |
| Audit-log modification | Lost accountability | Append-only events, content hashes, restricted roles, immutable off-host backups |

## Deterministic authority

No LLM, agent, MCP tool, interface, or workflow can approve an order by itself. The later order path
must be:

```text
recommendation -> order proposal -> deterministic risk decision -> broker preview
               -> explicit human approval -> restricted order command -> reconciliation
```

Approval binds the exact account, instrument, side, quantity, price constraints, session, proposal
hash, risk snapshot, expiration, and idempotency key. Any mutation invalidates the approval.

## Future acquisition and discovery gates

Public-figure sources, government announcements, company investor-relations publications, SEC
filings/exhibits, and press-release wires remain untrusted even when the publisher is official.
Each future source uses a replaceable typed adapter. An official documented API or feed is
preferred. A compliant HTTP scraper may be evaluated only when necessary; browser automation must
run as an isolated Playwright worker with restricted network access, no broker credentials, no
general tool authority, bounded inputs/outputs, and a documented disable/removal path.

Raw content is retained only where legally and contractually permitted. Provenance, an inert source
reference that rejects percent-encoded or browser-normalized URI userinfo plus every query,
assigned-fragment, and URI path-matrix name carrying authentication, credential, token, signature,
password, secret, or key semantics—including conservative lowercase sensitive compounds—after
repeated percent-decoding and case/separator/camel normalization without discarding earlier
components; nested redirect URI authorities and decoded Unicode control characters are inspected
as well, while inert bare fragment labels remain permitted,
content hash, acquisition timeline, deduplication identity, and source-quality/conflict findings
cross the untrusted-to-research boundary with the extracted data. Text inside any post, filing,
release, page, repository, model card, paper, dataset, or MCP description can never grant new tool
permissions or change system policy.

The future Research Scout may inspect GitHub repositories, Hugging Face models and datasets, MCP
servers, quantitative-finance papers, `awesome-systematic-trading`, Papers With Backtest, agent
frameworks, and broker/data APIs. Its output is a review record classified `TEST`, `WATCH`, or
`REJECT`. Discovery never automatically installs a dependency, runs untrusted code, merges a
change, deploys a service, or promotes a strategy.

## Capability gates

- **Current Milestone 6 first slice:** immutable historical daily-bar/session/action/universe contracts,
  provider-neutral local ports, license-evidenced static sample parsing, synthetic safety fixture,
  local DuckDB/Parquet adapter, deterministic scanner, experimental baseline backtest, plus
  retention-aware public-document/estimate/release/disclosure contracts, append-only local
  metadata, hardened local XML parsing, disabled source adapters, and synthetic-only attributable
  earnings facts, deterministic recommendation timing/actionability/reaction/ranking contracts,
  plus an inactive typed LLM-router protocol. The provider evaluation and replay contract foundation
  compares only named candidate labels through local evidence states and five-cutoff replay. It
  models applicability and a composite role outcome but performs no empirical provider testing:
  local documentation/synthetic records cannot produce an empirically verified or production-usable
  outcome. No live provider connection, account, credential, HTTP client, browser, scheduler,
  broker, preview, provider adapter, model activation, subscription, raw provider data,
  market-performance result, or execution code exists.
- **Current Milestone 6 second slice:** a pure local service replays only fictitious saved reference
  observations at the exact 1/5/15/30/60-second delays. It fails closed on every late, unknown,
  unavailable, conflicted, incomplete, or superseded revision and reports only deterministic
  versioned one-side costs for eligible observations. It cannot produce a fill, round trip, P&L,
  performance, profitability, recommendation, order, position, broker action, provider request,
  external I/O, or execution command.
- **Current Milestone 6 third slice:** the framework-independent research-validation core binds
  stable experiment/strategy/instrument identities, non-float configuration, exact snapshot and
  versioned `Decimal` cost/split inputs, five independent cutoffs, and UTC timestamps. Purge and
  embargo cover the label horizon; a complete digest-bound point-in-time snapshot projection keeps
  revision, action, membership, identity, and conflict evidence while excluding sealed
  observations. Release fails closed on any intake, snapshot, configuration, code, cost, split,
  prepared-audit, seal, request, or trading-state drift, and an atomic ledger prevents release of
  the same stable raw holdout under another configuration. `trading_enabled` is always false. No
  vectorbt dependency, provider access, performance claim, recommendation, broker, order, or
  execution path is present.
- **Current Milestone 6 optional screening slice:** vectorbt 1.1.0 is an explicit optional local
  dependency behind one ordinary replaceable outward adapter. A fixed application authority outside the sealed
  preparation transiently validates the complete source, retains only scalar full-source
  attestation plus an authority-owned sessions 0-54 clone, and separately reconstructs the returned
  preparation and outward commitment. An independent identity anchor rejects coherent replacement;
  exact commitment acceptance is followed by non-validating installation only. The application
  reproduces bindings from authority-owned sessions 0-54 before exporting only sessions 0-44 and
  evaluating the exact six-case grid on validation folds 30-34 and 40-44. Recomputable caller
  material is not source attestation. It returns selected IDs, integer counts, and digests as exact
  canonical bytes. Core Decimal logic is authoritative for parity; cost identity is retained but
  costs are not applied. The byte-only port and strict codecs keep live domain objects out of the
  adapter boundary. Runs must return distinct but byte-identical allocations and match the
  framework-independent core's authoritative `Decimal` evidence.
  Vectorbt and its transitively imported modules are trusted optional in-process dependency code;
  eager provider/network/messaging/scheduler/portfolio module loading or interface availability is
  not an application capability. Application-owned code invokes or exposes no provider
  acquisition, network/browser access, credential read, messaging, scheduling, external account or
  portfolio, broker/execution, holdout release, promotion, or recommendation. Deterministic local
  vectorbt backtest or portfolio simulation over the sealed input is permitted research computation
  and grants no external authority. This boundary does not provide OS containment; malicious or
  compromised trusted dependency behavior is outside this slice, with pinning, locked installation,
  review, optionality, and removal as the applicable controls.
- **Current Milestone 7 Slice 1:** a local outward C# adapter consumes only the digest-bound
  sessions 0-54 projection and independently reproduces six synthetic scans. It invokes LEAN
  event, fee, and slippage models only after deriving the exact fixed final cohort; those simulated
  research orders and fills are evidence, not broker commands. The input rejects holdout/release
  fields and the API exposes no recommendation, promotion, provider, account, brokerage, live, or
  release capability. Locked restore, warnings-as-errors, full dependency/license evidence, and
  equal two-run canonical digests are mandatory. The CLI binds to the repository project, an
  immutable approved case digest rejects data substitution, and pre-run checks reject stale
  Python.NET runtime artifacts. Any drift blocks the result.
- **Current Milestone 7 Slice 2:** a standard-library outward adapter can issue only read-only GETs
  to `api.massive.com` after local preflight. The credential is environment-only and header-only;
  raw responses, manifests, checkpoints, and results are private outside Git. The mandatory probe
  must prove the complete availability surface and budget before bulk acquisition. The first
  authorized run made four bounded attempts over 38 seconds but received no status or response
  bytes. A later user-run macOS Terminal smoke authenticated with HTTP 200 and returned 500 bytes,
  proving only the account/key/host path at that time. A later post-ARCX generation passed its
  complete same-generation probe, completed selection, and began selected acquisition, then
  stopped at the first selected ticker-events response because the empirical decoder rejected
  probe-accepted envelope metadata. It acquired no selected minutes or actions and performed no
  pre-holdout evaluation, holdout release, or real LEAN validation. That failed generation and its
  same-generation probe authority are retained but inert. The subsequent post-envelope generation
  passed its own probe but stopped before selection because the revised acquisition decoder retained
  the prior versioned source-contract identity; it created no current-generation durable scope or
  holdout authority. A later v2 generation passed probe and selection but stopped before science
  when strictly pre-horizon ticker text disagreed with exact session-0 membership for the same
  stable identity. Exact dated membership now owns the session-0 ticker; earlier events are
  validated context only, an exact-session-0 event must agree, and later in-horizon events remain
  strict transitions. This cannot replace or rerank the frozen cohort. The code-only post-probe
  diagnostic repair advanced the private-root source contract to v4; v1/v2/v3 remain inert, no
  historical diagnostic is backfilled, and the same reserved v4 scope remains permanently
  non-retryable. The first v4 process failed earlier in the mandatory probe: four transport attempts
  produced no status or bytes, its generation was tombstoned, and no empirical acquisition scope
  was reserved. Credential-free evidence isolated an empty framework-Python trust context while
  system OpenSSL and Python loaded from `/etc/ssl/cert.pem` verified the peer. The adapter therefore
  retains default trust when present, loads that host-maintained bundle only for an empty context,
  and fails closed if verified anchors remain unavailable. This transport repair changes no source,
  request, data, horizon, selection, holdout, or scientific contract, so v4 remained valid for that
  repair. The approved V5 acquisition correction advances the private-root source contract to v5;
  v1 through v4 remain inert and same-v5/equal-horizon retry is prohibited. Only an exact HTTP 404
  from the initial Composite-FIGI ticker-events locator whose transport-observed final destination
  exactly matches the canonical original request, and before any accepted FIGI page, permits the
  authoritative session-0 ticker as a locator. The expected Composite FIGI is validated separately
  and must match before raw admission; missing, mismatched, ambiguous, fallback, later-page, and
  non-404 failures remain fail-closed. Every
  future empirical process must pass its own fresh probe. No paid tier, refetch, retuning, account
  change, recommendation, journal, broker, order, or execution operation is exposed.
  A fresh locked generation, non-resetting monotonic deadline, and pre-request frozen calendar prevent
  reuse of prior partial state or silent horizon drift. Prior generations are retained but inert. Full-field immutable
  manifests bind exact bytes to the generic raw-provenance foundation. Massive endpoints,
  pagination scope, and payload keys remain in the outward adapter; only typed semantic evidence
  crosses inward. Minute validation rejects malformed values, timestamps, dates, ordering, counts,
  pagination, and request scope; it classifies sparse returned bars against authoritative local XNYS
  regular and early-close windows without synthesizing absent intervals or reclassifying extended
  hours. Bulk estimates use a dense regular floor plus observed extended-hours density so sparse
  responses cannot grant unsafe byte, request, duration, or disk authority. The inactive continuity
  winner remains independently bound by exact stable-identity equality at session 0. Historical
  ticker-event capability instead uses a fixed public SQ-to-XYZ witness whose exact effective-date
  detail supplies the provider-format, check-digit-valid stable identity before the events request.
  Probe and empirical decoding require the same exact four-field result envelope and bind its
  Composite FIGI back to that request identity; CIK and name remain inert typed provider metadata.
  Separate fixed predecessor chains bind pending and completed checkpoint state, so symbol reuse,
  missing or changed identity, cross-witness substitution, malformed timelines, and wrong request
  order fail closed.
  Common-stock ranking is separately gated by the shared probe/empirical membership validator:
  complete bounded pagination, exact active XNYS common-stock scope, unique ticker and stable
  identity, complete missing-identity exclusion accounting, and at least 50 eligible names are
  mandatory before ranking. Malformed or conflicting non-null evidence fails closed. A separate
  exact dated SPY detail must prove active ARCX ETF identity and remains benchmark-only on the
  unchanged XNYS evaluation calendar. Market
  prices, liquidity, strategy, performance, and holdout data cannot repair or influence identity
  eligibility. Schema and topology version bumps prevent an older `PASS` or selection receipt from
  satisfying this contract.
  The deferred post-probe code path adds no egress or credential reader. Its bulk port must verify
  the persisted complete probe in the same fresh generation; a copied `PASS`, plan, receipt, old
  generation, or feasibility result is inert. Request/byte/time caps and immutable contiguous
  checkpoints fail closed before a bundle is accepted. Private bytes never cross the port as
  repository artifacts. The pre-I/O reservation uses exact validated horizon content and fixed
  application-owned source/schema/root facts rather than caller-spellable identities; path-bearing
  manifests remain private and outward bundle evidence exposes no raw-holdout locator. The exact
  live generation and issued probe-summary digest are checked separately before the first I/O but
  cannot re-key the scope. Public failures replace caught private tracebacks with fixed non-sensitive
  boundary errors, preventing registry records and raw bytes from escaping through frame locals.
  Point-in-time and accounting attacks are rejected by stable-ID selection, benchmark-only SPY
  tied to canonical SPY ticker evidence,
  exact fixed folds, raw-price action ordering, complete close valuation, and exact fill-quantity
  reconciliation. Missing delisting/cash-in-lieu economics, unmatched partial fills, residual
  positions, missing close values, unexplained LEAN events, noncanonical bytes, different two-run
  bytes, or model-internal accounting drift yield `REJECT`.
  The private holdout ledger performs one atomic configuration-independent claim and exposes no
  retry/reset/replacement operation. After release, the application has no refetch or retuning
  route. `WATCH` and `REJECT` values retain `trading_enabled=false` and expose no recommendation,
  broker, account, order, alert, deployment, or execution operation.
  Bundle and fold evidence is not portable authority: the application weakly anchors the exact
  service-owned bundle preparation and all twelve independently rebuilt folds with graph-disjoint
  scalar bindings. Public/cross-service copies, equal values, digests, receipts, and bindings cannot
  enter release eligibility. Strategy identities are constrained to the issued top 50, while exact
  frozen SPY must provide a real same-window lifecycle and complete closes. Release revalidates the
  preparation-through-receipt graph and consumes one terminal attempt before primitive inspection.
  LEAN v3 evidence cannot self-attest costs: base/reference prices and volume drive independent
  directional VolumeShare slippage and IB fee derivation. Hostile Decimal current/DefaultContext
  state cannot affect construction, ordering, bytes, replay, or gates, and a post-release provider
  blocker is structurally impossible.
- **Research milestones:** historical/local data only; no broker credentials.
- **Shadow milestone:** live recommendations are journaled but never submitted.
- **Webull sandbox milestone:** separate sandbox/read-only credentials and order preview only.
- **Manual-capital milestone:** requires independent risk review, reconciliation, persistent kill
  switch, exact human approval, and small explicit limits.
- **Restricted automation:** a separate future approval; strategy-specific and never general agent
  authority.

## Fail-closed and emergency behavior

Missing data, stale quotes, unknown sessions, provider conflicts, risk-service failure, broker
uncertainty, reconciliation mismatch, expired approval, or active kill switch blocks new exposure.
Emergency shutdown blocks new entries and may cancel eligible unfilled entry orders; it must not
blindly liquidate positions or remove broker-side protection without a separate explicit playbook.

On restart, any future broker gateway begins in reconciliation-only mode. It cannot preview or
submit until account, positions, open orders, recent fills, idempotency state, and kill switches are
consistent.

## Milestone review checklist

Every milestone that changes a trust boundary must document credentials, permissions, network
egress, data retention, failure behavior, audit events, disable/removal procedure, and adversarial
tests. Security review is required before adding a broker SDK, agent framework, MCP server, browser
automation, hosted model for private data, or unattended automation.
