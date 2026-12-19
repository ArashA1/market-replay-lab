# ADR 0001: Begin with a Modular Monolith

- **Status:** Accepted
- **Date:** 2026-08-04

## Context

AI Trading Lab must support data ingestion, research, earnings analysis, scoring, validation,
interfaces, risk, and eventual broker connectivity. Premature microservices would add deployment,
network, schema, and failure complexity before component behavior is proven. A monolith without
module boundaries would make external frameworks difficult to replace and could let research or
interface concerns leak into risk logic.

## Decision

Begin as a Python modular monolith using a `src` package, explicit domain/application modules, and
ports-and-adapters dependency direction.

- Permanent domain logic remains independent of providers, databases, web frameworks, agents,
  vectorbt, LEAN, and brokers.
- Integrations implement typed ports and may be installed as optional dependency groups later.
- Modules communicate in process initially.
- PostgreSQL/outbox jobs, separate processes, and separate hosts are introduced only when concurrent
  writers, durability, or financial isolation require them.
- Research and execution become separate deployable boundaries before automated live trading.

## Consequences

Positive:

- Simple local development and deterministic tests.
- Explicit ownership without distributed-system overhead.
- External tools remain replaceable.
- Modules can later become services without redesigning domain language.

Costs:

- Architectural dependency rules must be tested and reviewed.
- A single repository does not itself provide runtime financial isolation.
- Later extraction requires stable ports and careful migration.

## Rejected alternatives

- **Microservices from Milestone 1:** too much operational complexity and too little proven need.
- **One framework as the platform:** violates replaceability and financial-authority boundaries.
- **Unstructured scripts/notebooks as the core:** insufficient typing, reproducibility, and auditability.
