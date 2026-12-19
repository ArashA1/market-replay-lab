# Tools and Costs

**Status:** Roadmap inventory; documentation is not approval to install, purchase, or connect a
service.

## Purpose and status vocabulary

This inventory records expected adoption gates without making volatile pricing claims. Exact
prices, plan terms, licenses, entitlements, and data rights must be verified from the official
source at the milestone when a purchase or installation is considered.

Roadmap milestone numbers follow the canonical map in `docs/PRODUCT_DELIVERABLES.md`.
[initial project notes](archive/initial-project-context.md) is contextual background and does not define a separate
sequence.

Provider-specific evidence, unknowns, and documentation-only evaluations live in the
[provider matrix](requirements/provider-matrix.toml); this inventory does not duplicate or grant
those provider claims.

The first local-only M6 slice is the provider evaluation and replay contract foundation. Its Alpaca
Free, FMP Basic, SEC EDGAR, and issuer IR labels are typed comparison inputs with explicit local
evidence states, not an empirical provider evaluation or approval to connect, purchase, subscribe,
use credentials, retain provider data, or change any status in this inventory.

- `NOW`: already required or in use for the current repository workflow.
- `LATER`: approved direction, but only at the stated milestone and after its gate.
- `EVALUATE`: candidate requiring a benchmark, security/license review, or concrete use case.
- `REJECTED`: reviewed and not approved; retained so the decision is visible.

## Inventory

| Tool or service | Purpose | Roadmap milestone | Install/setup instruction | Free or paid | Expected cost | Credentials required | Security/trust-boundary impact | Status |
|---|---|---|---|---|---|---|---|---|
| uv | Locked Python environments and builds | 1A | Use the version range and locked commands in `README.md` | Free/open source | No expected license cost | No | Executes package installation/build steps; lockfile and package-index trust matter | `NOW` |
| Python | Core implementation language | 1A onward | Use the repository-supported Python version | Free/open source | No expected license cost | No | Runs project and dependency code; maintain supported/patched runtime | `NOW` |
| GitHub | Private source control and future CI/review | 1A onward | Keep the repository private; add CI only in an approved milestone | Free and paid plans | Verify plan/runner/storage cost before an upgrade | User/org credentials | Holds source and CI secrets; least-privilege tokens and protected workflows required | `NOW` |
| Docker | Reproducible integration and later deployment boundaries | Later local/deployment milestones | Install from the official distribution only when a milestone needs containers | Free/paid depending use and license | Verify license and plan terms at adoption | Usually no; registry credentials may be needed later | Daemon and image supply-chain access are high trust; pin and scan images | `LATER` |
| DuckDB | Local analytical storage/query engine | 3 | Added as the single locked M3 runtime dependency for a local typed immutable-snapshot/Parquet adapter | Free/open source | No expected license cost; local compute/storage only | No | Reads local research data; adapters preserve complete provenance, conflicts, and immutable artifact identity | `NOW` |
| Parquet | Versioned columnar research artifacts | 3 | Written locally through the approved DuckDB adapter as immutable, content-verified full snapshots | Open format; implementation supplied by DuckDB | No expected format cost; storage only | No | Files can contain licensed data; retention and provenance rules apply | `NOW` |
| PostgreSQL | Durable concurrent metadata and service storage | 12 | Deploy a pinned supported release with backups and least-privilege roles | Free/open source; hosting may be paid | Verify hosting/operations cost at deployment | Database credentials | New durable trust boundary containing research metadata and possibly private state | `LATER` |
| pgvector | Initial vector retrieval inside PostgreSQL | After 12 | Enable a compatible pinned extension after retrieval benchmarks and schema review | Free/open source; hosting may be paid | Incremental database compute/storage; verify at milestone | Database credentials through PostgreSQL | Embeddings may expose source content; inherit database access and retention controls | `LATER` |
| OpenBB | Replaceable normalized financial-data interface | Provider evaluation at 3 | Evaluate a pinned release and provider entitlements before adding an optional adapter | Open-source core plus potentially paid data/services | Verify provider, licensing, and platform costs during evaluation | Provider/platform keys may be required | External data and plugins are untrusted; never make OpenBB canonical truth | `EVALUATE` |
| vectorbt 1.1.0 community edition | Fast hypothesis and parameter-sensitivity screening | 6 | Optional `research-vectorbt`; PyPI wheel SHA-256 `7fa055ccdb16a266b349e7b322410525c2923b119e13ac292b99bc4a9a5b2885` | No purchase for local noncommercial use | Apache 2.0 with Commons Clause; private local noncommercial use only; commercialization requires fresh legal/license review | Local CPU/RAM only; no provider or credential activation | Replaceable outward selection-only adapter behind a bounded byte port; cannot release holdouts, promote strategies, own risk, or execute | `OPTIONAL_LOCAL` |
| QuantConnect LEAN | Independent event-driven validation | 7 | Slice 1 pins local `QuantConnect.Lean` `2.5.17924` and .NET SDK `10.0.302` for synthetic pre-holdout comparison only; no container or service | Open-source Apache-2.0 engine; no hosted/data cost in Slice 1 | Complete locked transitive license audit in `docs/evidence/milestone-7-lean-validation.md` | None; no account, provider, or secret | Outward C# validation boundary only; no canonical strategy ownership, promotion, holdout release, brokerage, or production authority | `NOW` |
| External UI | Candidate chat, Telegram, scheduling, and research interface | 10 | Evaluate a pinned isolated release with trading disabled and benchmark it against the core | Verify license and service dependencies | Verify all current software/model/hosting costs before trial | Interface/model/Telegram credentials may be required | Agent/interface supply-chain and egress risk; no broker credentials or risk authority | `EVALUATE` |
| Hermes | Optional general conversational interface | Future, only for a concrete unmet need | Evaluate in isolation; avoid duplicate scheduling/memory ownership | Verify license and service dependencies | Verify current model/hosting costs before trial | Model/interface credentials may be required | Broad agent/tool surface; no financial authority or execution credentials | `EVALUATE` |
| n8n | Optional visible workflow retries and approval transport | Future, when a concrete workflow needs it | Evaluate a pinned isolated deployment with least-privilege connectors | Self-hosted and paid offerings may exist | Verify license, hosting, and plan terms at adoption | Connector/service credentials | Stores workflow data and secrets; must not own strategy, risk, or direct execution | `EVALUATE` |
| OpenAlice | Candidate interface or agent system | 10 | First verify project identity, license, maintenance, and fit; test only in isolation | Unknown until verified | Verify before any trial or purchase | Unknown until verified | Unreviewed agent/tool supply chain; no credentials or financial authority during evaluation | `EVALUATE` |
| Webull SDK/MCP | Later broker/data reads and typed order previews | 11 | Verify official support and entitlements; use sandbox/read-only before preview evaluation | Brokerage/data terms vary | Verify API, market-data, and account costs at milestone | Dedicated least-privilege broker credentials | Critical financial boundary; MCP/SDK cannot bypass core risk and no placement is allowed at M11 | `EVALUATE` |
| Playwright | Isolated fallback for permitted public-source acquisition | 4 | Add only for a source with no reliable API/feed, after compliance and isolation review | Free/open source; runtime/hosting costs possible | Verify worker compute and maintenance cost at source review | Site credentials only if expressly permitted | Browser content is hostile; isolate network, filesystem, secrets, tools, and outputs | `LATER` |
| DigitalOcean | Candidate notify-only VPS hosting | 12 | Create a least-privilege account/project only after local V1 stability and deployment review | Paid hosting | Volatile; verify current regional compute, storage, backup, and egress prices at purchase | Cloud account/API credentials | Internet-facing infrastructure and backups; notify-only, no unrestricted execution | `LATER` |
| Colab Pro | Optional GPU experiments | Defined benchmark only | Subscribe only for a time-bounded experiment; never store broker credentials there | Paid subscription | Volatile; verify current regional plan and limits before purchase | Google account | Hosted notebooks and third-party runtime; unsuitable for private broker state or 24/7 operation | `EVALUATE` |
| DeepSeek V4 Flash alias | Documented inactive bulk extraction/analysis routing alias | 5 contract only | No setup, provider import, adapter, key, environment lookup, or call exists; a future benchmark needs explicit approval | Unknown until verified | No current cost because the alias is inactive; verify model, token, retention, and regional terms before any future use | No | Untrusted future model boundary; deterministic validation and authority gates remain required | `EVALUATE` |
| OpenAI GPT-5.6 alias | Documented inactive escalated-reasoning routing alias | 5 contract only | No setup, provider import, adapter, key, environment lookup, or call exists; a future benchmark needs explicit approval | Unknown until verified | No current cost because the alias is inactive; verify current pricing, retention, and regional terms before any future use | No | Untrusted future model boundary; cannot set score, rank, recommendation, risk, order, or execution state | `EVALUATE` |
| Hugging Face | Model/dataset discovery and optional hosting | 6 Scout/future model benchmark | Scout metadata first; download/run only after license, provenance, and security review | Free and paid offerings | Verify model, compute, storage, and hosting costs for the chosen use | Account/token for gated or hosted assets | Models/datasets/code are untrusted supply-chain inputs and may have restrictive licenses | `EVALUATE` |
| Papers With Backtest | Research discovery source | 6 Scout evaluation | Treat listings and code links as leads; reproduce independently before testing | Verify access terms | Verify any current access or linked-service cost | Verify at evaluation | Published results/code can be biased or malicious; never promote directly | `EVALUATE` |
| TradingView | Human charting/alert comparison candidate | Later research/interface evaluation | Use manually first; verify permitted APIs, exports, alerts, and licensing before integration | Free and paid plans | Volatile; verify plan and market-data fees at purchase | User account; integration credentials if supported | External alerts/data are non-authoritative research inputs and cannot initiate orders | `EVALUATE` |

No entry in this table authorizes installation, account creation, credential use, data acquisition,
deployment, or trading functionality. Those actions require the assigned milestone's explicit
approval and security review.
