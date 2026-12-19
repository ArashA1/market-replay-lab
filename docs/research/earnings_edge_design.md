# Point-in-Time Pre-Close Earnings-Edge Research Design

**Status:** preregistration design only  
**Requirement:** `REQ-EARN-006` (deferred)  
**Boundary:** no provider activation, acquisition, model training, recommendation, or trading

## Research question

Can information demonstrably knowable before a frozen pre-close cutoff improve three separate
out-of-sample estimates for scheduled earnings reporters: post-release direction, realized
magnitude relative to the options-implied move, and tradeability after conservative costs?

The study must answer this cross-sectionally. It may not begin with interesting winners, liquid
names, large surprises, or cases selected after the release. Negative results, abstentions, missing
labels, and failed data-quality gates are retained.

## Cohort and cutoff preregistration

For each versioned exchange session, the cohort is every issuer that the point-in-time earnings
calendar classified as a scheduled BMO or AMC reporter by the applicable cutoff. Membership is
frozen before outcomes exist. Each candidate is bound at freeze time to an application-issued
canonical `earnings_event_family_id` for exactly one stable issuer identity, fiscal period, and
earnings-event kind. This is a distinct economic-event identity. The existing domain
`ReleaseFamilyId` and `ReleaseFamily` are exact-content syndication only: they group byte-identical
copies of one public document and must never be used as the economic-event or holdout-uniqueness
key.

One application-owned canonical assignment/alias registry is the only authority that may issue or
resolve an `earnings_event_family_id`. In one atomic assignment it binds the stable
issuer/period/kind tuple and every known provider calendar ID, calendar lineage, document ID,
exact-content release-family ID, correction, postponement, ticker/security alias, and revision to
that economic event. Callers and providers cannot supply, select, substitute, or re-key the
canonical ID. A previously bound alias cannot move to a different event, and a previously claimed
issuer/period/kind tuple cannot receive a second canonical ID. Ambiguous, conflicting, or re-keyed
alias evidence yields an explicit abstention/rejection without changing any prior binding.
Corrections, postponements, rescheduled dates, cutoff drift, document successors, provider aliases,
and successor experiments/configurations/models/splits do not mint a new economic-event identity.

Cutoff construction is fixed before evaluation:

- AMC events use 3:45 p.m. `America/New_York` on the scheduled reporting session.
- BMO events use 3:45 p.m. `America/New_York` on the immediately preceding eligible exchange
  session.
- Exchange sessions, holidays, early closes, and predecessor/next-session relationships come from
  a versioned exchange calendar. The local cutoff is converted to and stored as UTC; a fixed UTC
  offset is prohibited because daylight-saving rules can change it.
- An early-close session whose market closes before 3:45 p.m. requires a preregistered earlier
  exchange-calendar-derived cutoff or is excluded with an explicit reason. It is never silently
  shifted after observing an outcome.

Calendar additions, removals, BMO/AMC changes, cancellations, and postponements learned after the
cutoff remain visible as later revisions but cannot rewrite frozen cohort membership. Multiple
securities for one issuer, ticker changes, mergers, delistings, and sector membership use stable,
effective-dated identities. Every included and excluded candidate retains its selection reason.

The full scheduled cohort remains in the audit set, including cases that later become unusable.
Actual-release reconciliation is a separate revision-aware gate. Every purported actual release
must resolve through that registry to the same `earnings_event_family_id` and retain its immutable
artifact identity, exact-content `ReleaseFamilyId` when present, publication time, first defensible
source availability, all five knowledge timestamps, revision lineage, cancellation/postponement
state, and quality/conflict evidence. The event abstains from model evaluation when the
attributable actual release was published or available at or before the decision cutoff, when its
publication or availability is unknown, when economic-event attribution is ambiguous, when
visible revisions conflict, or when the event was cancelled or postponed. A release after a
label-specific checkpoint makes that label missing; none of these states removes the scheduled
candidate from the frozen cohort.

## Point-in-time data contract

Every feature input must identify its provider/source, immutable artifact or observation identity,
source event and publication time, first defensible availability, local ingestion, revision
availability, parsing, recording, economic-effective time, and quality/conflict state. Historical
selection applies all five knowledge cutoffs. Unknown availability is never backdated; it uses the
documented local-ingestion fallback with an uncertainty flag or forces abstention.

The current cohort event has a hard feature quarantine. Its actual release, reported outcome,
guidance, commentary, current-event surprise, post-release prices, and any derivative or revision
of those artifacts are label-only evidence and may never enter a feature snapshot, even if a
source timestamp is malformed or an early release made the artifact knowable by cutoff. A
historical feature may use only a distinct, earlier completed `earnings_event_family_id` whose
evidence passed every cutoff. The feature manifest records the canonical economic-event identities
it consumed and must prove that the current event family and every outcome/label artifact are
absent. Exact-content release-family aliases cannot make the current economic event appear to be a
different historical feature event.

The future implementation must freeze and version feature definitions, transformations,
winsorization, missingness treatment, universe policy, exchange calendar, model, calibrator, cost
policy, and split policy before touching the final holdout.

## Feature families

Features remain attributable and separately inspectable rather than being collapsed into an
opaque narrative score:

1. **Consensus and revisions:** point-in-time estimate level, dispersion, contributor count where
   entitled, and revision direction/velocity over preregistered windows.
2. **Prior guidance:** exact attributable guidance ranges, withdrawals, changes, and uncertainty;
   later restatements do not replace the version knowable at cutoff.
3. **Surprise history:** prior comparable actual-versus-consensus surprises and reaction labels,
   using only estimates and actuals that were then available.
4. **Price and volume:** pre-cutoff returns, gaps, realized volatility, relative volume, momentum,
   and market/sector-relative state from completed or explicitly cutoff-truncated bars.
5. **Valuation:** point-in-time multiples and denominators with period, currency, revision, and
   missing-value semantics; no later fundamental revision leaks backward.
6. **Liquidity:** price, dollar volume, spread, quote depth when available, halt/session state, and
   conservative capacity flags.
7. **Short interest:** publication date, settlement/as-of date, availability lag, float basis, and
   staleness. Economic as-of is not treated as public availability.
8. **Sector and theme evidence:** effective-dated classifications and attributable, timestamped
   evidence. Narrative or retrieved similarity is not an authoritative fact.
9. **Options-implied move:** complete quote and calculation evidence described below.
10. **Attributable operational indicators:** issuer- and sector-appropriate measures such as
    restaurant traffic or backlog only when the definition, coverage, source, timestamp, revision,
    mapping, and historical availability are defensible. Proxy selection is frozen before
    evaluation and missing coverage remains missing.

Feature availability flags are modeled explicitly. Imputation cannot make an unavailable feature
appear contemporaneously observed. Provider disagreements and conflicting calculations stay
separate and may trigger `WAIT` or `NO_TRADE`.

## Options-implied move

Each estimate records source, observed timestamp, underlying reference and timestamp, event date,
expiration, strike-selection rule, calculation method and version, option bid/ask values, quote
spread, contract multiplier, and quality flags. The preferred expiration and strike rule is
preregistered without seeing the realized move.

A future deterministic calculator may, for example, report an at-the-money straddle mid divided
by the contemporaneous underlying reference. Mid, natural, and alternative vendor estimates are
different named methods; they are not silently averaged. Wide, crossed, stale, zero-bid, missing,
or non-synchronous markets fail quality gates. Conflicting defensible estimates remain visible to
the model and evaluation, and large disagreement can force abstention.

The implied move is a priced magnitude, not a directional probability or expected profit. A
correct direction forecast can still lose money in options when the realized move is less than or
equal to the priced move, when volatility contracts, or when spreads and other costs dominate.

## Decoupled outputs

One model or coordinated model set produces three separately calibrated records:

- **Direction:** probability of positive, negative, and practically flat post-release return at
  each preregistered checkpoint.
- **Magnitude:** a distribution or quantiles for absolute move and the ratio of realized absolute
  move to the point-in-time implied move. It does not inherit the direction probability.
- **Tradeability:** expected value after the versioned spread, slippage, fees, borrow, capacity,
  and options-premium assumptions applicable to the hypothetical instrument. It must retain every
  cost component and cannot be presented as a fill or recommendation.

Raw model scores are not probabilities. Calibration is measured out of sample. A candidate can be
directionally interesting but magnitude-insufficient or untradeable; no output overrides another.

## Labels and evaluation checkpoints

The future implementation must preregister exact price-source and mark-selection rules. Missing or
unreliable marks become explicit missing labels rather than a zero return. Each label binds the
exact `earnings_event_family_id` plus the selected actual-release document/exact-content family
version and its publication/availability evidence. For a post-release label, the first mark that
is permitted to represent the post-release state is its post-release anchor. The label is eligible
only when one unambiguous, non-conflicted, non-cancelled, non-postponed attributable actual release
has known source-publication and first-defensible-availability times, both strictly after the
decision cutoff and strictly before that anchor/checkpoint. Relative-return,
maximum-adverse-excursion, and net-cost labels inherit the eligibility of their underlying raw
window.

Every ineligible label remains attached to its frozen cohort member with an explicit missing or
not-applicable reason, including `release_at_or_before_cutoff`, `release_time_unknown`,
`earnings_event_family_ambiguous`, `release_conflict`, `release_cancelled`, `release_postponed`,
`release_after_checkpoint`, and `checkpoint_not_applicable`. A later release can make a later
checkpoint eligible, but it cannot retroactively populate an earlier checkpoint or feature.

- **Close to after-hours:** for AMC only, official cutoff-session close to a fixed, preregistered
  after-hours checkpoint no later than the session's extended-hours end. BMO records this label as
  not applicable.
- **Next open:** official pre-release close to the first eligible post-release regular-session
  opening print.
- **Next close:** official pre-release close to the first eligible post-release regular-session
  close.
- **Five-session drift:** first eligible post-release close to the close five eligible exchange
  sessions later, with corporate actions and missing sessions handled by versioned policy.
- **Market- and sector-relative return:** each compatible raw return minus its same-window
  point-in-time market and effective-dated sector benchmark return.
- **Maximum adverse excursion:** worst eligible path return against the hypothetical direction
  within each checkpoint window, using only timestamped marks allowed by the label policy.
- **Net result after costs:** the preregistered hypothetical payoff less all versioned costs. It is
  research evidence, not a realized fill, account result, or profitability claim.

### Corporate-action and price-basis integrity

Every raw return or path checkpoint—close-to-after-hours (`close-to-AH`), next-open, next-close, and
five-session—and every market or sector benchmark mark must bind to one preregistered versioned
corporate-action/adjustment plus price-basis policy. Each endpoint and intrawindow path mark retains
its instrument identity, timestamp/session, source, declared price basis, policy version, and the
complete action and adjustment evidence visible under all five knowledge cutoffs no later than
that mark's label checkpoint. Every pair of endpoints, every path, and every benchmark window must
have compatible declared bases under the same policy; adjusted and unadjusted values cannot be
mixed or silently normalized.

The policy must cover splits, cash and other dividends, spin-offs, mergers, symbol changes, and
delistings, including effective-dated successor/security identity and terminal-value treatment.
It must state whether each raw label is a price-return or total-return quantity and apply only a
supported deterministic treatment. Missing, conflicting, late, or unverified action/adjustment
evidence, a mixed or unknown price basis, incomplete five-cutoff-visible history, or an unsupported
deterministic treatment makes the affected raw label explicitly missing. A relative return,
maximum-adverse-excursion, or net-cost derivative inherits that missing state from any raw,
benchmark, or path input and cannot recalculate, impute, or otherwise revive the label.

The design-only split regression fixes a pre-release close of 100 followed by a 2-for-1 split and
next-open raw mark of 50. A supported common-basis adjustment produces the policy-defined
split-neutral result (zero before independent economics/costs), and the case must never become a
-50% next-open label. Failure cases must cover every raw endpoint, every market/sector benchmark
mark, every maximum-adverse-excursion path mark, and every relative-return, MAE, and net-cost
derivative for missing/conflicting/late/unverified action evidence, mixed bases, and unsupported
treatment.

Results are reported by BMO/AMC, liquidity, size, sector, data-quality, and uncertainty buckets as
sample sizes permit. Slices are preregistered; sparse groups are shown with uncertainty and are not
mined for a favorable story.

## Validation and leakage controls

- Use expanding or rolling walk-forward splits ordered by decision cutoff.
- Purge at least the maximum label horizon and embargo adjacent samples that share post-event
  information, overlapping return windows, or issuer-linked observations.
- Fit feature transforms, selection, model parameters, and calibration only inside each training
  fold. Calibration receives its own out-of-sample partition.
- Preserve the final contiguous holdout untouched until the complete intake, data snapshot,
  configuration, code, feature, cost, model, calibration, and split fingerprints are frozen.
- Do not treat the current M6 raw holdout identity as the `REQ-EARN-006` never-reuse boundary. It
  includes exact knowledge cutoffs, so a later but semantically equivalent cutoff can produce a
  different identity for the same earnings-event cohort.
- The future earnings application must issue one stable `holdout_family_id` as durable lineage
  metadata for the preregistered research lineage; callers cannot select or
  substitute it. Derive a canonical `holdout_cohort_id` from the ordered set of immutable
  `earnings_event_family_id` values assigned to its holdout. Both identities are independent of
  experiment/configuration, model, feature set, calibrator, cost policy, split policy, and
  semantically irrelevant cutoff drift that leaves cohort membership unchanged.
- One application-owned atomic GLOBAL canonical economic-event overlap registry is the uniqueness
  authority for every earnings holdout. Both the canonical cohort and this global registry use
  only registry-issued `earnings_event_family_id` values, never provider/calendar/document aliases
  or exact-content `ReleaseFamilyId` values. On commitment, it compares the candidate canonical
  event set with every set previously committed or released, regardless of `holdout_family_id`.
  It rejects an exact set match or any non-empty intersection across the same or different family
  IDs, then atomically persists the application-issued holdout-family association and canonical
  event-set claim only when the candidate is disjoint and every alias is unambiguously resolved. A
  read-then-write check is invalid. `holdout_family_id` cannot scope, weaken, or bypass global
  event uniqueness. Exact cutoffs and all other inputs remain fingerprinted for reproducibility
  even though they cannot create a new family/cohort reuse identity.
- Design-only cross-family substitution regressions are mandatory: after committed claim
  `F1 -> {A, B}`, exact substitution `F2 -> {A, B}` must be rejected, and partial substitution
  `F2 -> {A, C}` must be rejected. A distinct family ID never turns either candidate into a new
  holdout.
- The design-only alias regression is also mandatory: after canonical economic event `E1` and
  provider/content alias `A` are claimed, a provider/content alias `A2` for the same stable
  issuer/fiscal-period/earnings-kind tuple must canonicalize to `E1`; a later holdout containing
  `A2` is rejected as overlap with `E1`. If `A2` is unresolved, ambiguous, conflicting, or attempts
  to re-key an existing alias, neither the alias assignment nor the holdout claim may commit.
- Report discrimination and calibration (including Brier/log loss and reliability by bucket),
  magnitude error/coverage, tradeability after costs, abstention coverage, and uncertainty—not
  only hit rate or average return.
- Correct for repeated hypothesis and slice evaluation. Failed specifications remain in the
  experiment journal; the untouched holdout is not reused to tune a successor.

## Abstention policy

`WAIT` or `NO_TRADE` is required for high predictive uncertainty, material model disagreement,
insufficient expected value after costs, failed calibration, low liquidity/capacity, stale or wide
option markets, missing critical features, unresolved source conflicts, unknown timing, or bad
data quality. Coverage and outcomes for abstained cases are reported so abstention cannot hide
errors by silently dropping difficult observations.

## Development-only hypothesis cases

The August 11, 2026 names CRWV, CAVA, HRB, SMCI, LITE, and NBIS are quarantined examples for
hypothesis development only. Their inclusion here asserts no calendar fact, outcome, edge, or data
quality. They may help enumerate candidate mechanisms and failure modes but must never enter
validation, calibration, or the untouched holdout, and their later outcomes must not change the
preregistered design.

## Explicit non-scope

This document makes no profitability claim and authorizes no provider connection, data purchase or
acquisition, credential, dataset retention, feature computation, model training, vectorbt or LEAN
integration, recommendation, alert, portfolio action, broker access, order, or execution. Every
such step requires a separately approved requirement slice and its own legal, security, data, and
validation evidence.

## Acceptance evidence for a future implementation

A future implementation is incomplete until it proves the full frozen cohort, immutable
canonical economic-event binding distinct from exact-content release-family deduplication,
atomic alias assignment, revision-aware actual publication/availability gating, current-event
feature quarantine, per-checkpoint label eligibility/reasons, cutoff and calendar semantics,
five-cutoff feature provenance, revision/conflict retention, deterministic implied-move calculations,
decoupled outputs, every checkpoint label, complete corporate-action/adjustment and compatible
price-basis evidence, derivative missingness propagation, cost model, purge/embargo, calibration,
abstention, and immutable fingerprinting with focused tests. Holdout tests must cover a later but
cohort-equivalent cutoff, successor configurations/models/splits, exact event-set reuse, partial
event-set overlap, exact and partial cross-family family-ID substitution, the `E1`/`A`/`A2` alias
case, and unresolved alias rejection against the single global registry. Label-integrity tests must
cover the 100-to-50 split case plus every raw, benchmark, path, and derived checkpoint failure. The
implementation must also document source entitlement and retention, dependencies, exact
validation results, and the absence of any trading or execution surface.
