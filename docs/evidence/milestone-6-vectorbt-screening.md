# Milestone 6 Optional vectorbt Screening Evidence

**Status:** Implemented evidence. `REQ-RESEARCH-003` completed after its locked
validation and review gates passed.

## Approved scope

This slice adds one explicitly installed local research adapter. The builder accepts only an exact,
integrity-revalidated `PreHoldoutResearchValidation` whose retained graph contains the digest-bound
sessions 0-54 projection. The application-owned issuance authority exact-validates the complete
caller source only transiently, retains only scalar full-source attestation plus an independent
sessions 0-54 projection, and separately reconstructs the returned preparation and outward release
commitment. A separate identity anchor rejects direct construction, coordinated equal-content
replacement, whole-record replacement, and cross-preparation substitution.

Screening rederives the source projection and seal, then exports only sessions 0-44. The ten input
cells cover only validation sessions 30-34 and 40-44. Sessions 45-64 and every holdout release,
promotion, recommendation, provider, account, broker, order, and execution operation are absent
from the case, evidence, port, and adapter.

## Boundary and deterministic evidence

The application-owned port is exactly
`ParameterScreeningPort.execute(case_bytes: bytes) -> bytes`. No live case, callback, engine, or
evaluator crosses it. The ordinary in-process vectorbt adapter strictly reconstructs the bounded
case, performs deterministic local vectorbt computation over those caller-supplied bytes, and
returns strict canonical evidence bytes. Local backtest or portfolio simulation is research
computation only; it grants no external portfolio, account, broker, execution, release, or
promotion authority.

The symmetric case codec applies a 128 KiB preparse cap and accepts only canonical ASCII JSON with
exact keys, recursive exact built-in types, bounded text/integers/decimals/collections, the fixed
six-configuration grid, sessions 0-44, ten evaluation cells, and byte-identical re-encoding.
Evidence has a 64 KiB preparse cap and the same strict canonical discipline.

The framework-independent core calculates momentum, relative volume, medians, and every gate using
only `Decimal` and integers. The adapter may use float arrays internally, but only selected stable
instrument identities and integer counts enter evidence. The application immediately captures an
identity-distinct copy of each exact built-in byte result, retains the first capture across all
follow-up work, and requires two distinct byte-identical runs, the exact case digest, every one of
the 60 configuration/fold/session cells, ten sensitivity cells, and exact core `Decimal` parity.

## Dependency and license record

- Distribution: `vectorbt==1.1.0`, PyPI only, optional extra `research-vectorbt`.
- Upstream tag: `v1.1.0`.
- Upstream commit: `259d2d89fe2e7638baf3ca76c394937cd32b656d`.
- PyPI wheel SHA-256: `7fa055ccdb16a266b349e7b322410525c2923b119e13ac292b99bc4a9a5b2885`.
- License: Apache License 2.0 with Commons Clause. Approved use is private, local, and
  noncommercial only. Commercialization requires a fresh license/legal review.
- Neither `full` nor `rust` extras are present. The optional dependency is absent from default sync
  and removable by omitting `--extra research-vectorbt`.

Vectorbt is a trusted optional in-process research dependency. Importing it may eagerly load
transitive provider, network, messaging, scheduler, or portfolio modules and may make their
interfaces available in the Python process. Mere transitive loading or interface availability is
not an application-owned capability. The application-owned adapter, port, and service do not
invoke or expose provider download or acquisition, network/browser access, credential reads,
messaging, scheduling, external accounts or portfolios, brokers, execution, holdout release, or
recommendation/promotion. Their output contains only configuration/fold/session identity, selected
instrument IDs, integer counts, and canonical SHA-256 digests; it contains no return, fill, P&L,
ratio, performance, or profitability claim.

This ordinary in-process boundary is not OS-level containment. The pin, optional extra, locked
installation, review evidence, and removal switch govern trusted-dependency adoption; malicious or
compromised vectorbt or transitive dependency behavior is outside this slice's boundary. No
subprocess, worker, process group, container, or OS sandbox is introduced or claimed.
