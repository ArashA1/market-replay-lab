# Milestone 6 Validation and Closeout Evidence

**Scope:** merged local Milestone 6 slices  
**Canonical architecture:** [Milestone 6 research architecture](../architecture/m6_design.md)

## Implemented evidence map

| Slice | Requirement | Implementation evidence | Focused test evidence |
|---|---|---|---|
| Provider evaluation/replay contracts | `REQ-PROVIDER-004`, `REQ-PROVIDER-005` | `src/ai_trading_lab/domain/provider_bakeoff.py`, `src/ai_trading_lab/application/provider_bakeoff.py` | provider bakeoff domain, application, and contract tests |
| Saved-event delay replay | `REQ-VALIDATION-001` | `src/ai_trading_lab/domain/delay_replay.py`, `src/ai_trading_lab/application/delay_replay.py` | delay replay domain, application, and contract tests |
| Research-validation core | `REQ-RESEARCH-001` | `src/ai_trading_lab/domain/research_validation.py`, `src/ai_trading_lab/application/research_validation.py`, application-owned release port | research-validation domain and application tests |
| Optional vectorbt screening | `REQ-RESEARCH-003` | `src/ai_trading_lab/domain/parameter_screening.py`, `src/ai_trading_lab/application/parameter_screening.py`, byte-only outward adapter | parameter-screening domain, application, adapter, contract, and architecture tests |

Detailed, slice-specific evidence remains in:

- [provider evaluation and replay](milestone-6-provider-bakeoff.md);
- [saved-event delay replay](milestone-6-delay-replay.md); and
- [research-validation core](milestone-6-research-validation.md).

## Holdout-release assurance

The merged research-validation service registers the canonical holdout commitment during
preparation through one ledger selected at application composition. Release does not accept a
per-call ledger. It recomputes every bound input and asks that same authority to atomically compare
the immutable commitment and claim the stable raw holdout identity once.

Focused tests cover conflicting-registration rejection, missing or mismatched commitments,
one-time release across configurations, exact unchanged retry rejection, release through separate
services sharing one authority, and the absence of a substitute-ledger parameter. These tests use
an in-memory adapter. A durable, production-grade atomic ledger adapter remains mandatory before
any multi-process or operational holdout workflow and is not implemented here.

This evidence applies only to M6's exact raw observation-partition identity. That identity includes
the five knowledge cutoffs, so these tests do not establish the stronger `REQ-EARN-006` guarantee
against reuse of an equivalent or overlapping earnings-event cohort under later-equivalent
cutoffs or successor models/configurations/splits. The existing `ReleaseFamilyId`/`ReleaseFamily`
contract is exact-content syndication only and is not an economic-event uniqueness key. The
required application-issued `earnings_event_family_id`, its single canonical assignment/alias
registry, stable earnings holdout-family metadata, canonical cohort identity, and single
application-owned atomic GLOBAL canonical economic-event overlap registry remain deferred. The
assignment registry must atomically bind provider calendar IDs/lineages, document/exact-content
families, corrections, postponements, ticker/security aliases, and revisions to stable
issuer/period/kind identity and reject ambiguous, conflicting, or re-keyed aliases. Canonical
cohorts and the global overlap registry use only those economic-event IDs. Design-only assertions
lock exact `F2 -> {A, B}` and partial `F2 -> {A, C}` substitution after `F1 -> {A, B}`, plus the
`E1`/`A`/`A2` alias case and no-commit behavior for unresolved aliases; no M6 runtime code
implements them.

The future earnings label design also binds every raw close-to-after-hours (`close-to-AH`),
next-open, next-close, and five-session return/path checkpoint and every benchmark mark to one versioned
corporate-action/adjustment and price-basis policy. It requires complete five-cutoff-visible action
evidence for splits, dividends, spin-offs, mergers, symbol changes, and delistings, compatible
declared bases, and fail-closed missingness for conflicting, late, unverified, mixed-basis, or
unsupported treatment. Relative-return, MAE, and net-cost derivatives cannot revive a missing raw,
benchmark, or path input. Design-only assertions lock the 100-to-50 split regression and failure
coverage for every raw, benchmark, path, and derived checkpoint; no M6 runtime code implements
these earnings-label rules.

## Closeout conclusions

- The custom core remains independent of vectorbt and every provider, agent, broker, and interface.
- Point-in-time research retains five independent knowledge cutoffs, revision/conflict evidence,
  exchange-session identity, purge, embargo, and an untouched holdout.
- Financial inputs use deterministic versioned `Decimal` calculations; no binary float becomes an
  authoritative research cost.
- Every implemented M6 path is local and trading-disabled.
- No result in these slices is a fill, P&L, market-performance result, strategy promotion, or
  profitability claim.

## Deferred work

`REQ-RESEARCH-003` is implemented by the separately approved optional vectorbt screening slice.
`REQ-SCOUT-001` records a separately approved research-only discovery pipeline. The pre-close
earnings-edge evaluation in `REQ-EARN-006` is design-only, including its economic-event label
gates, current-event feature quarantine, canonical economic-event alias/overlap registries, and corporate-
action/price-basis label integrity. None of these deferred requirements is implementation or
adoption authority.
