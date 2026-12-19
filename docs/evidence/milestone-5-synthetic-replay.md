# Milestone 5 Synthetic Earnings Replay Evidence

Milestone 5 validates only provider-neutral, fictitious XML documents under
`tests/fixtures/milestone5/`. The issuers are `EQUITY ALPHA`, `EQUITY BETA`, and `EQUITY GAMMA`;
their symbols are `EQA`, `EQB`, and `EQG`. Their positive, mixed, and negative outcomes are
synthetic test inputs, not market data, source claims, or profitability evidence.

Each fixture is retained as exact UTF-8 bytes through the existing synthetic retained-bytes policy.
Tests bind every normalized fact and mapping to immutable raw-artifact provenance, a specific
document, exact byte offsets, and exact source text. They exercise estimate surprise, missing or
unmapped evidence, revision conflicts, guidance states, reaction transitions, actionability gates,
recommendation expiry, separate corporate-insider/congressional dimensions, and rank exclusions.

No external artifact was researched, downloaded, or connected. No fixture, test, or conclusion
asserts anything about a real issuer. A future AAOI regression is optional only after an
authoritative artifact plus sufficient project-use and redistribution rights have been documented;
it is not part of this milestone.

The LLM router has deterministic test doubles only. Its inactive routing policy documents the
aliases `deepseek_v4_flash` for inexpensive bulk tasks and `openai_gpt_5_6` for difficult or
high-consequence reasoning. It has no vendor SDK, adapter, provider call, network path,
credential, or environment-variable lookup. Router candidates remain untrusted and must pass
deterministic exact-span validation before later normalization; they cannot set score, rank,
recommendation, risk, order, or execution state.
