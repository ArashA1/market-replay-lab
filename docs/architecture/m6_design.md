# Milestone 6 Research Architecture

**Status:** implemented local core with deferred outward integrations  
**Requirements:** `REQ-PROVIDER-004`, `REQ-PROVIDER-005`, `REQ-VALIDATION-001`,
`REQ-RESEARCH-001`, and implemented `REQ-RESEARCH-003`; deferred `REQ-SCOUT-001`

## Boundary and ownership

Milestone 6 closes with three merged, local-only capabilities: provider evaluation/replay
contracts, deterministic saved-event delay replay, and a framework-independent research-validation
core. Permanent experiment identity, split policy, point-in-time selection, research costs,
holdout isolation, and release policy remain in the custom domain and application layers. A
provider, research framework, interface, agent, or persistence adapter cannot become their
authority.

The optional vectorbt adapter recorded by `REQ-RESEARCH-003` is implemented as a later bounded M6
slice behind the byte-only outward port described below. The research-only Scout recorded by
`REQ-SCOUT-001` remains deferred. Discovery can produce only `TEST`, `WATCH`, or `REJECT` evidence
and cannot install, execute, merge, deploy, or promote anything automatically.

## Canonical holdout commitment

`ResearchValidationService` is the application-owned authority for a prepared experiment. At
application composition it receives one `HoldoutReleaseLedger`; neither preparation nor release
accepts a caller-supplied ledger. This prevents a release caller from substituting a new authority
after the holdout is sealed.

Preparation derives one canonical `HoldoutReleaseCommitment` from the exact intake, source
snapshot, pre-holdout audit unit, configuration, code and data versions, cost policy, split policy
and plan, five knowledge cutoffs, holdout identity, seal, and experiment fingerprint. The service
then calls `register_canonical_commitment`:

- the first commitment for a stable raw holdout identity is registered immutably;
- an exact retry may be accepted idempotently; and
- a conflicting commitment for that identity must fail without overwriting the original.

The stable raw holdout identity is independent of configuration and experiment fingerprints.
Changing tuning inputs therefore cannot disguise a second use of the same raw holdout.

That guarantee is deliberately limited to the exact M6 observation partition identity. The
identity also hashes the five knowledge cutoffs, so a later cutoff can produce a different raw
identity even when the economically relevant earnings-event cohort is unchanged. M6 therefore
does not satisfy the stronger `REQ-EARN-006` claim that an earnings holdout family is never reused
across successor experiments. No M6 runtime contract or test should be cited as that proof.

## Atomic compare-and-release

Release recomputes every sealed input and the canonical commitment before constructing a claim.
The ledger operation `claim_matching_release(commitment, claim)` is one atomic state transition:

1. compare the supplied commitment with the immutable registered commitment;
2. verify that the stable raw holdout identity has not already been released; and
3. record the release claim exactly once.

A missing or mismatched commitment, an already consumed identity, a non-atomic implementation, or
any drift in the recomputed binding fails closed. A read followed by an independent write is not a
valid implementation of this port because two workers could both observe an unreleased identity.

The merged slice proves these semantics with an in-memory test adapter only. Production or
multi-process use requires a separately approved durable adapter with a database uniqueness or
compare-and-swap primitive, transactional durability, restart-safe state, and concurrency tests.
No such adapter, database, deployment, or operational release process is implemented by M6.

## Point-in-time validation flow

```text
canonical intake + complete snapshot
    -> deterministic purge / validation / embargo folds
    -> digest-bound pre-holdout audit unit
    -> immutable canonical commitment registration
    -> unchanged-input release request
    -> atomic commitment compare + one-time claim
    -> complete released holdout audit unit
```

All timestamps are timezone-aware with UTC as canonical storage. All five knowledge cutoffs remain
independent. Configuration rejects binary floating point and authoritative costs use versioned
finite `Decimal` values. `trading_enabled` is always false.

## Deferred research extensions

The pre-close earnings-edge design in
[earnings_edge_design.md](../research/earnings_edge_design.md) is a preregistration design under
`REQ-EARN-006`, not an M6 implementation. It may reuse the M6 validation contracts only after a
separately approved slice defines authorized point-in-time data, feature calculation, training,
and evaluation. The design does not activate providers, acquire data, train a model, run vectorbt,
produce recommendations, or enable trading.

That future slice must add a canonical economic-event identity distinct from the existing domain
`ReleaseFamilyId`/`ReleaseFamily`, which remain exact-content syndication only. One
application-owned canonical assignment/alias registry issues `earnings_event_family_id` from
stable issuer identity, fiscal period, and earnings-event kind and atomically binds every provider
calendar ID, calendar lineage, document/exact-content-family ID, correction, postponement,
ticker/security alias, and revision. Providers/callers cannot supply or re-key that ID;
ambiguous/conflicting/re-keyed aliases fail closed, and corrections, postponements, cutoff drift,
and successors cannot mint a second identity for the same economic event.

The future slice also owns stable earnings holdout-family/cohort identity and one application-owned
atomic GLOBAL canonical economic-event overlap registry. The application issues
`holdout_family_id` as durable lineage metadata; it is not caller-selectable and cannot scope,
weaken, or bypass global event uniqueness. Canonical cohort and global overlap sets contain only
registry-issued `earnings_event_family_id` values. On commitment, the registry compares the
candidate set with every previously committed or released earnings holdout regardless of family
ID, rejects exact or any non-empty intersection across the same or different family IDs, and
atomically persists the family association with the canonical event-set claim only when disjoint
and every alias is resolved. Canonical cohort identity remains independent of
experiment/configuration/model/feature/calibrator/cost/split changes and semantically irrelevant
cutoff drift. Design-only contract regressions require `F1 -> {A, B}` then `F2 -> {A, B}` exact
substitution and `F1 -> {A, B}` then `F2 -> {A, C}` partial substitution to fail. After `E1`/`A`
is claimed, alias `A2` for the same issuer/period/kind must canonicalize to `E1` and fail overlap;
an unresolved or conflicting `A2` cannot commit.

Every future raw close-to-after-hours (`close-to-AH`), next-open, next-close, and five-session
return/path checkpoint, plus every benchmark mark, must bind one preregistered versioned
corporate-action/adjustment and price-basis policy. Compatible declared bases and complete action
histories visible under all five cutoffs no later than each checkpoint are mandatory for splits,
dividends, spin-offs, mergers, symbol changes, and delistings. Missing, conflicting, late, or
unverified evidence, mixed bases, or unsupported deterministic treatment makes the raw label
missing; relative return, MAE, and net-cost derivatives inherit missingness and cannot revive it.
The design-only 100-to-50 split case must never produce a -50% next-open label, and failures must
cover every raw, benchmark, path, and derived checkpoint. No current M6 runtime action contract or
test proves these future label rules. This deferred design does not modify or weaken the current M6
exact-partition release boundary.

## Safety invariants

- No M6 service exposes broker, order, position, fill, or execution behavior.
- No provider record or local synthetic replay establishes production eligibility or a
  profitability claim.
- Holdout release is application-owned and cannot be delegated to an LLM, agent, interface, or
  research framework.
- Strategy promotion cannot rely on one engine, metric, model, dataset, or holdout inspection.
- Missing, late, conflicted, stale, or structurally incomplete evidence fails closed.
