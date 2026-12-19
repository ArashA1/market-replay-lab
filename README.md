# Market Replay Lab — Market Analyzer

[![CI](https://github.com/ArashA1/market-replay-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/ArashA1/market-replay-lab/actions/workflows/ci.yml)

Full Python quantitative market analysis, historical equities scanning, and deterministic point-in-time event-replay codebase. Replays earnings revisions against explicit availability cutoffs, enforces walk-forward holdout isolation, persists append-only audit logs, and cross-validates strategy outputs against an independent .NET 10 QuantConnect LEAN harness.

## Architecture

| Layer | Contents |
|---|---|
| [`src/ai_trading_lab/domain/`](src/ai_trading_lab/domain) | Typed immutable models for market data, point-in-time timestamps, revision provenance, instruments, earnings, ranking, walk-forward splits, journals, and validation evidence. |
| [`src/ai_trading_lab/application/`](src/ai_trading_lab/application) | Historical research, delay-replay engine, earnings analysis, candidate ranking, parameter screening, empirical failure closure, and local shadow orchestration, plus typed ports (`application/ports/`). |
| [`src/ai_trading_lab/adapters/`](src/ai_trading_lab/adapters) | DuckDB historical storage, filesystem/JSONL append-only stores, standard-library HTTPS empirical data adapter with cross-platform CA fallback, `vectorbt` parameter screening, and LEAN bridge. |
| [`src/ai_trading_lab/interfaces/`](src/ai_trading_lab/interfaces) | Four CLIs: `local_shadow`, `historical_research`, `lean_validation`, and `massive_validation`. |
| [`validation/lean/`](validation/lean) | Pinned .NET 10 QuantConnect LEAN cross-validation harness verifying deterministic canonical match against Python outputs. |
| [`tests/`](tests) | Architecture boundary tests, port/contract tests, unit tests, and end-to-end CLI tests (2,270+ tests total). |
| [`docs/`](docs) | Architecture specs, data contracts, ADRs, threat model, and validation evidence notes. |

```mermaid
flowchart LR
    A[Market data & XML fixtures] --> B[Typed domain & cutoff validation]
    B --> C[DuckDB store & replay engine]
    C --> D[Ranking, JSON report & JSONL journal]
    B --> E[Walk-forward & holdout guards]
    C --> F[vectorbt screening & .NET LEAN validator]
```

## Run the Offline Replay CLI

Requires Python 3.12 and `uv` 0.12.x.

```sh
uv sync --locked
mkdir -p demo
uv run --locked python -m ai_trading_lab.interfaces.local_shadow \
  --fixture tests/fixtures/milestone5 \
  --recommendations-out demo/recommendations.jsonl \
  --journals-out demo/journal.jsonl \
  --output demo/report.json
```

See [`examples/report.json`](examples/report.json) for sample output generated from the synthetic earnings fixtures.

## Automated Checks and CI

```sh
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy --strict src tests
uv run --locked pytest
uv build
```

GitHub Actions runs three jobs on every push to `main`:
1. **Quality checks** — Ruff formatting, Ruff linting, strict `mypy`, full `pytest` suite, and `uv build`.
2. **Independent LEAN validation** — builds the pinned .NET 10 validator with `--warnaserror` and requires deterministic canonical match on synthetic data.
3. **Optional vectorbt screening** — syncs the `research-vectorbt` extra and verifies screening, contract, and architecture boundary regressions.
