# Milestone 7 Slice 1: independent LEAN validation

Status: active local implementation for `REQ-VALIDATION-002`. This slice is validation evidence,
not strategy promotion, a profitability claim, or execution authority.

This document remains the Slice 1 synthetic contract. The separately bounded Slice 2 private
real-data acquisition/probe design is recorded in
[m7_real_data_validation.md](m7_real_data_validation.md); its first mandatory provider probe is
blocked before any bulk acquisition or real-data LEAN run, so `REQ-VALIDATION-002` remains active.

## Bounded data flow

The application case builder accepts one exact `PreHoldoutResearchValidation`. Accessing its
`pre_holdout_snapshot` revalidates the digest-bound projection before the builder exports exactly
sessions 0-54. The case contains raw synthetic bars only for the seven non-conflicted intake
instruments. It retains `bbb` identity, membership, and unresolved-critical-conflict evidence only;
no `bbb` bar or corporate action is exported. The case contains no sessions 55-64, holdout
observation, seal, commitment, release request, or release authority.
Memberships that continue beyond session 54 are represented as open at the projection boundary;
their original future endpoint is not exported. Python and C# reject every membership endpoint,
signal schedule, raw input, bar, action, or session timestamp outside the 55-session boundary,
and both serialized boundaries reject `bbb` observations.

```text
PreHoldoutResearchValidation
  -> Python case builder and canonical SHA-256 case
  -> IndependentValidationEngine port
  -> local C# LEAN adapter (locked packages, no network at runtime)
  -> six independent scanner results + final-cohort execution evidence
  -> two-run SHA-256 and field comparison
  -> MATCH | MISMATCH | ENGINE_ERROR
```

The canonical transport digest is an immutable Slice 1 anchor. Python and C# reject any otherwise
self-consistent serialized mutation before execution, so the outward engine cannot substitute data
while retaining the builder-issued pre-holdout snapshot identity.

The framework-independent domain owns `IndependentValidationCase`,
`IndependentEngineEvidence`, `IndependentValidationComparison`, and `ValidationStatus`. The
application owns case construction and comparison. The port depends only on the domain. The
subprocess and QuantConnect types exist only in the outward adapter and `validation/lean` project.

## Independent calculation

`validation/lean/Program.cs` independently uses 21 completed sessions, raw bars, a split-adjusted
20-session start close, prior-20 medians, a `$5` close gate, a `$10M` median-dollar-volume gate,
and stable descending momentum/RVOL ranking with stable instrument-ID tie breaking and a maximum
of five candidates. C# `decimal` calculations are rounded with `MidpointRounding.ToEven` to 18
decimal places only after ranking. Ranking retains the unquantized precision-28 momentum and RVOL
values; a runtime near-tie invariant fails if quantization could collapse the sort. Python
canonical values use a local precision-28 `ROUND_HALF_EVEN` context and the same 18-place quantum.
All six signal, entry, and exit schedules; raw inputs; versions; components; exclusions; and ranks
are compared.

Only the independently derived `2022-03-09` cohort may reach the event-model section. Any cohort
change records a blocked reason and emits no transaction evidence. The fixed execution uses USD
100,000 cash, 19% per security, whole shares, long-only leverage 1, maximum 95% gross exposure,
and the remaining 5% as a fee/slippage reserve. It explicitly constructs US-equity hours and raw
daily subscriptions, then invokes LEAN `EquityFillModel`, `InteractiveBrokersFeeModel`, and
`VolumeShareSlippageModel(0.025, 0.1)` for five MOO buys and five MOC sells.
Before `MATCH`, the application independently reconstructs the ten fixed orders and fills from the
case and reconciles order types, sides, timestamps, whole-share quantities, fill/slippage formulas,
IB fee amounts, cash recurrence, holdings, gross exposure, reserve, and portfolio value. Invalid
evidence is retained as `MISMATCH`; malformed process evidence is an `ENGINE_ERROR`.

## Safety boundary

The executable reads one bounded local JSON file and writes one canonical JSON object. It has no
provider, data acquisition, account, credential, brokerage connection, recommendation, promotion,
holdout-release, deployment, or live-execution operation. The Interactive Brokers type is a local
fee calculator only. Mismatch and engine error are terminal fail-closed validation statuses.
Neither status, including `MATCH`, can promote a strategy.
The CLI does not accept an executable or project path: it resolves `dotnet` from the controlled
environment and always runs this repository's `validation/lean/LeanValidation.csproj`. Both the
adapter and MSBuild run target reject any stale `Python.Runtime.dll` before no-build execution.
