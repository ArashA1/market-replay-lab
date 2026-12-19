"""Generic untrusted LLM candidate boundary; no provider adapter or activation is present."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.data import QualityStatus
from ai_trading_lab.domain.identifiers import VersionRef
from ai_trading_lab.domain.temporal import UtcTimestamp
from ai_trading_lab.domain.timing import EvidenceSpan


def _require_text(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field} must not be blank")
    return normalized


class LLMTask(StrEnum):
    """Allowed research-assistance tasks; all outputs stay untrusted candidate data."""

    STRUCTURED_EXTRACTION = "structured_extraction"
    CLASSIFICATION = "classification"
    EVIDENCE_MAPPING = "evidence_mapping"
    ESCALATED_REASONING = "escalated_reasoning"


class LLMRouteAlias(StrEnum):
    """Documented inactive aliases only; these names do not import, contact, or activate vendors."""

    DEEPSEEK_V4_FLASH = "deepseek_v4_flash"
    OPENAI_GPT_5_6 = "openai_gpt_5_6"


def evidence_artifacts_have_accepted_quality(evidence: object) -> bool:
    """Return whether each exact untrusted-input span is backed by an accepted artifact."""
    if not isinstance(evidence, tuple) or not evidence:
        return False
    try:
        return all(
            isinstance(item, EvidenceSpan)
            and item.document.artifact.quality.status is QualityStatus.ACCEPTED
            for item in evidence
        )
    except (AttributeError, TypeError):
        return False


@dataclass(frozen=True, slots=True)
class InactiveLLMRoutingPolicy:
    """Document the future cost-aware route while making activation impossible in Milestone 5."""

    version: VersionRef
    bulk_alias: LLMRouteAlias = LLMRouteAlias.DEEPSEEK_V4_FLASH
    escalated_alias: LLMRouteAlias = LLMRouteAlias.OPENAI_GPT_5_6
    enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")
        if not isinstance(self.bulk_alias, LLMRouteAlias):
            raise TypeError("bulk_alias must be an LLMRouteAlias")
        if not isinstance(self.escalated_alias, LLMRouteAlias):
            raise TypeError("escalated_alias must be an LLMRouteAlias")
        if self.enabled is not False:
            raise ValueError("Milestone 5 routing policy is documented but cannot be activated")

    def route_for(self, task: LLMTask) -> LLMRouteAlias:
        """Describe the future alias choice without issuing a request or enabling a provider."""
        if not isinstance(task, LLMTask):
            raise TypeError("task must be an LLMTask")
        return self.escalated_alias if task is LLMTask.ESCALATED_REASONING else self.bulk_alias


@dataclass(frozen=True, slots=True)
class LLMRouterRequest:
    """One generic typed research request bounded to immutable exact evidence spans."""

    request_id: str
    task: LLMTask
    schema_version: VersionRef
    requested_at: UtcTimestamp
    evidence: tuple[EvidenceSpan, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", _require_text(self.request_id, "request_id"))
        if not isinstance(self.task, LLMTask):
            raise TypeError("task must be an LLMTask")
        if not isinstance(self.schema_version, VersionRef):
            raise TypeError("schema_version must be a VersionRef")
        if not isinstance(self.requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("evidence must contain only EvidenceSpan values")
        if not all(item.is_raw_available_at(self.requested_at) for item in self.evidence):
            raise ValueError(
                "LLM requests must not predate source availability, local ingestion, or recording"
            )
        if not evidence_artifacts_have_accepted_quality(self.evidence):
            raise ValueError("LLM request evidence artifacts must all have accepted quality")


_FORBIDDEN_DECISION_FIELD_FRAGMENTS = frozenset(
    {
        "action",
        "decision",
        "score",
        "rank",
        "recommend",
        "risk",
        "order",
        "execut",
        "profit",
    }
)


def claim_payload_validation_reasons(
    field_path: object, candidate_value: object, evidence: object
) -> tuple[str, ...]:
    """Return deterministic rejection codes for untrusted claim data.

    The application boundary repeats constructor checks because deserialized
    transport data can bypass ordinary dataclass construction.
    """
    reasons: list[str] = []
    if not isinstance(field_path, str) or not field_path.strip():
        reasons.append("claim_field_path_invalid")
    else:
        segments = tuple(
            part
            for part in field_path.casefold()
            .replace("-", "_")
            .replace(".", "_")
            .replace("/", "_")
            .split("_")
            if part
        )
        if any(
            forbidden in segment
            for segment in segments
            for forbidden in _FORBIDDEN_DECISION_FIELD_FRAGMENTS
        ):
            reasons.append("claim_attempts_decision_authority")
    if not isinstance(candidate_value, str) or not candidate_value.strip():
        reasons.append("claim_candidate_value_invalid")
    if (
        not isinstance(evidence, tuple)
        or not evidence
        or not all(isinstance(item, EvidenceSpan) for item in evidence)
    ):
        reasons.append("claim_evidence_invalid")
    return tuple(reasons)


@dataclass(frozen=True, slots=True)
class LLMClaim:
    """An untrusted string candidate with exact supporting spans, not an authoritative field value."""

    field_path: str
    candidate_value: str
    evidence: tuple[EvidenceSpan, ...]

    def __post_init__(self) -> None:
        field_path = _require_text(self.field_path, "field_path")
        if "claim_attempts_decision_authority" in claim_payload_validation_reasons(
            field_path, self.candidate_value, self.evidence
        ):
            raise ValueError(
                "LLM claims cannot set action, decision, score, ranking, recommendation, risk, "
                "order, or execution"
            )
        object.__setattr__(self, "field_path", field_path)
        object.__setattr__(
            self, "candidate_value", _require_text(self.candidate_value, "candidate_value")
        )
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ValueError("claim evidence must be a non-empty tuple")
        if not all(isinstance(item, EvidenceSpan) for item in self.evidence):
            raise TypeError("claim evidence must contain only EvidenceSpan values")


@dataclass(frozen=True, slots=True)
class LLMRouterResponse:
    """A router response that remains untrusted until application validation accepts its spans."""

    request_id: str
    task: LLMTask
    schema_version: VersionRef
    received_at: UtcTimestamp
    claims: tuple[LLMClaim, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", _require_text(self.request_id, "request_id"))
        if not isinstance(self.task, LLMTask):
            raise TypeError("task must be an LLMTask")
        if not isinstance(self.schema_version, VersionRef):
            raise TypeError("schema_version must be a VersionRef")
        if not isinstance(self.received_at, UtcTimestamp):
            raise TypeError("received_at must be a UtcTimestamp")
        if not isinstance(self.claims, tuple):
            raise TypeError("claims must be a tuple")
        if not all(isinstance(claim, LLMClaim) for claim in self.claims):
            raise TypeError("claims must contain only LLMClaim values")


@runtime_checkable
class LLMRouter(Protocol):
    """Replaceable application boundary for untrusted candidate generation only."""

    def route(self, request: LLMRouterRequest) -> LLMRouterResponse:
        """Return candidates; this protocol cannot set actions, decisions, scores, recommendations, risk, orders, or execution."""
        ...
