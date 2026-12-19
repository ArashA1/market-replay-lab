# Requirements Ledger

`ledger.toml` is the sole semantic source of truth for individual product requirements.
`id-registry.txt` is an append-only, IDs-only issuance ledger: it contains no titles, status, or
other semantics and an issued identifier is never reused. `provider-matrix.toml` stores provider
comparison evidence without making an adoption, purchase, credential, or connection authorized.

`docs/PRODUCT_DELIVERABLES.md` remains the sole authority for milestone order, names, outcomes,
and safety boundaries. This ledger refines those roadmap entries; it cannot change their scope.
`docs/TOOLS_AND_COSTS.md` remains the tool/adoption/cost inventory and links to the provider
matrix instead of duplicating provider claims.

The matrix's completed documentation-level market-data-provider evaluation is FMP. It is a
documentation record only: it authorizes no provider adoption, data acquisition, credential,
connection, paid plan, or redistribution right. OpenBB is an interface, not a canonical provider,
and is not counted as that evaluation.

## Schema and status lifecycle

Every `[[requirements]]` record has: `id`, `title`, `description`, `user_value`, `status`, `owner`,
`dependencies`, `acceptance_criteria`, `consequential_risks`, `unresolved_decisions`,
`roadmap_anchor`, `adr_links`, `test_links`, `implementation_evidence`, `supersession_target`, and
`disposition_reason`.

The only statuses are `proposed`, `planned`, `active`, `deferred`, `implemented`, `rejected`, and
`superseded`.

- A requested feature resolves to an existing ID, or receives an appended new ID and ledger record,
  before implementation begins.
- `proposed` becomes `planned` only after roadmap ownership is explicit; `planned` can become
  `active` during its approved milestone and `implemented` only with both test and implementation
  evidence.
- `deferred` records remain in the ledger forever unless they become `active`, `rejected`, or
  `superseded`; deletion is prohibited.
- `rejected` requires a non-empty `disposition_reason`.
- `superseded` retains the original record, requires a non-empty `supersession_target` that names
  another issued requirement, and records why it was replaced in `disposition_reason`.
- Reviewers compare the approved-base and proposed ledgers. Removed IDs, a missing deferred record,
  or a deferred status change without an explicit disposition reason is a blocker.

The contract test validates the current ledger's schema, allowed statuses, registry equality and
order, required roadmap coverage, disposition evidence, and provider-matrix completeness. It does
not silently migrate, regenerate, or rewrite the ledger.

## Capture and disposition

Feature requests are captured before code changes. Record the user value, acceptance criteria,
risks, unresolved decisions, roadmap anchor, dependencies, and test/implementation evidence when
available. Keep future work `deferred`; do not turn a roadmap statement into implementation
authority. Changes to a requirement's semantics are review-visible edits to this ledger, while the
registry preserves issued identity order.

## Data Subscription ROI Gate

No paid data source is adopted, purchased, connected, or granted credentials because it appears in
the matrix. A proposed subscription remains deferred unless a preregistered comparison shows a
material, reproducible improvement in data quality, coverage, latency, or research evidence that
outweighs subscription and operational cost. The comparison must record candidate datasets,
point-in-time behavior, licensing/redistribution terms, entitlements, failure modes, total cost,
and a deterministic acceptance threshold. Without that evidence, the decision defaults to defer or
reject. An interface such as OpenBB is not canonical market-data truth and cannot bypass this gate.

## Milestone 3 legal-data gate

Synthetic fixtures are test data only and must never be represented as real market history. A real
stock-and-ETF static sample may enter the historical pipeline only with locally retained explicit
project-use and redistribution permission, attribution/license evidence, acquisition date, and a
verified checksum. Missing evidence blocks the product implementation; it is not replaced by a
download, a provider call, a private credential, or an invented claim.
