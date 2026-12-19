# Milestone 6 Research-Validation Core Evidence

**Requirement:** `REQ-RESEARCH-001`  
**Boundary:** local, deterministic, framework-independent, and trading-disabled

## Implemented result

This bounded slice adds canonical experiment intake and deterministic walk-forward planning without
integrating a research engine. Frozen, slotted standard-library domain contracts bind stable
experiment, strategy, and instrument identities to an exact historical-snapshot digest, data and
code versions, a type-tagged configuration, a versioned `Decimal` cost policy, a versioned split
policy, five independent knowledge cutoffs, and UTC-aware creation time. Binary floats are rejected
from authoritative configuration and research-cost boundaries. Both experiment intake and holdout
release require `trading_enabled=False`.

The existing synthetic 65-session fixture uses train=25, validation=5, step=10, purge=5,
embargo=5, holdout=10, and label horizon=5. It deterministically produces:

- fold 0: train 0-24, purge 25-29, validation 30-34, embargo 35-39;
- fold 1: train 0-34, purge 35-39, validation 40-44, embargo 45-49;
- holdout purge 50-54; and
- untouched holdout 55-64.

Purge and embargo must each cover the complete label horizon. Later training cannot include an
earlier embargo, and the plan rejects gaps before the sealed holdout. The pre-holdout result is a
digest-bound complete `HistoricalSnapshot` projection: complete point-in-time-visible bar/action/
membership revision histories, identity assignments, and visible conflict classifications travel together. It
contains no session, bar, or action from the sealed range and fails closed on requested revision,
membership, identity, or unresolved-critical conflict ambiguity.

Release recomputes the canonical source digest, split plan, experiment binding, complete pre-holdout
projection/digest, and holdout seal. It fails closed if the intake, snapshot content or manifest
identity, configuration, code/data version, versioned `Decimal` cost policy, split policy/plan,
prepared audit unit, request, or trading-disabled state differs. The stable raw holdout identity
excludes configuration and experiment fingerprints. A required application-owned ledger atomically
claims that identity, preventing another configuration from releasing the same snapshot/range/
instrument/cutoff holdout. A successful release returns the holdout as another complete,
digest-bound `HistoricalSnapshot` audit unit.

## Focused evidence

`tests/unit/domain/test_research_validation.py` covers canonical scalar typing, rejection of binary
floats, `Decimal` scale normalization, versioned costs, leakage-boundary policy validation, and the
exact required partitions.

`tests/unit/application/test_research_validation_application.py` uses the existing synthetic
65-session fixture to prove that the pre-holdout audit unit contains no holdout session/bar/action,
complete visible revision histories support deterministic terminal selection, all five knowledge cutoffs fail
independently when too early, unresolved conflicts and cutoff-invisible actions fail closed, each
fingerprint input fails when changed, frozen-object trading/prepared mutation is rejected, and one
stable raw holdout identity cannot be released twice across configurations.

## Explicit exclusions and next slice

This slice adds no vectorbt or other framework, parameter search, strategy result, performance or
profitability claim, provider or network access, credential, recommendation, order, broker,
execution, deployment, or holdout-based promotion decision. `REQ-RESEARCH-003` records optional
vectorbt hypothesis screening as the immediately following separately approved bounded slice. It
must remain an outward adapter and cannot become canonical strategy authority, release a holdout,
or promote a strategy by itself.
