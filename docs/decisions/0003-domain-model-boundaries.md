# ADR 0003: Separate Internal Domain Models from Boundary Validation Models

- **Status:** Accepted
- **Date:** 2026-08-04

## Context

The earlier architecture proposal suggested strict frozen Pydantic models for all domain records.
Pydantic is valuable at configuration, provider, API, and serialization boundaries, but making
every permanent internal value object depend on it would couple core domain logic to a validation
framework and blur the distinction between trusted domain state and untrusted transport input.

The custom core must remain framework-independent and straightforward to test. No actual domain
models are part of Milestone 1A.

## Decision

Use two explicit model families in future milestones:

1. **Permanent internal domain objects and entities** use frozen, slotted standard-library
   dataclasses. Constructors or domain factories enforce trusted invariants using standard Python
   types, `Decimal`, enums, and timezone-aware datetimes.
2. **Boundary models** use Pydantic v2 for configuration, external APIs, provider payloads, broker
   payloads, and serialization/validation adapters.

Conversions between boundary and domain models are explicit adapter functions. Domain modules do
not import Pydantic, provider SDKs, database models, or web-framework schemas. A Pydantic object is
not stored as or passed off as a permanent domain entity.

## Rationale

- Standard-library dataclasses keep core logic lightweight and framework-independent.
- `frozen=True` prevents ordinary mutation; `slots=True` gives explicit fields and compact objects.
- Pydantic remains at the locations where untrusted or serialized data genuinely requires parsing,
  validation errors, aliases, and schema generation.
- Explicit conversion makes trust transitions visible and testable.

## Consequences

Positive:

- The permanent domain core can survive changes to Pydantic, FastAPI, providers, or serialization
  formats.
- Internal invariants and external validation concerns remain distinct.
- Domain tests can run without large integration dependencies.

Costs:

- Boundary and domain representations require conversion code.
- Some fields may appear in both model families.
- Round-trip, mapping, and version-compatibility tests are mandatory.

## Guardrails

- Domain dataclasses must use `frozen=True` and `slots=True` unless a later ADR documents a concrete
  exception.
- Financial values use `Decimal` or integer minor units with explicit unit/currency semantics.
- Boundary validation must reject naive timestamps and binary floats where they could become
  authoritative financial values.
- Pydantic is not added as a dependency until a milestone implements a real configuration or
  external boundary that needs it.
- Persistence and broker SDK classes remain adapter representations, not a third domain model.

## Rejected alternatives

- **Pydantic for every internal object:** unnecessary framework coupling.
- **Unfrozen dataclasses/dictionaries:** weak invariants and accidental mutation.
- **Validation only in callers:** inconsistent trust boundaries and difficult audits.
