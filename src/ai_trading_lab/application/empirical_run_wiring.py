"""Narrow application orchestration for one future M7 empirical invocation."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast

from ai_trading_lab.application.deferred_real_data_validation import (
    DeferredRealDataValidation,
    DeferredRealDataValidationFailure,
)
from ai_trading_lab.application.ports.empirical_diagnostics import (
    canonical_empirical_diagnostic,
    empirical_observation_dict,
    empirical_observation_is_unknown,
    unknown_empirical_observation,
)
from ai_trading_lab.domain.real_data_validation import (
    AcquisitionBudget,
    PrivateValidationOutcome,
    SelectionAcquisitionPlan,
    TerminalValidationEvidence,
    canonical_real_data_decimal,
)

_FIXED_PRE_RELEASE_BLOCKER = "pre-release validation failed closed"
_FIXED_INTERNAL_BLOCKER = "empirical run failed closed"


@dataclass(frozen=True, slots=True)
class EmpiricalRunEvidence:
    """Repository-safe terminal projection; private records never cross this value."""

    outcome: PrivateValidationOutcome
    blocker: str | None
    failure_diagnostic: object = field(default_factory=unknown_empirical_observation)
    terminal: TerminalValidationEvidence | None = None

    def __post_init__(self) -> None:
        if type(self.outcome) is not PrivateValidationOutcome:
            raise TypeError("empirical outcome must be WATCH or REJECT")
        if self.outcome is PrivateValidationOutcome.WATCH:
            if self.blocker is not None or type(self.terminal) is not TerminalValidationEvidence:
                raise ValueError("WATCH requires complete terminal evidence and no blocker")
        elif self.blocker is None and type(self.terminal) is not TerminalValidationEvidence:
            raise ValueError("pre-terminal REJECT requires one fixed blocker")
        if self.blocker not in {None, _FIXED_PRE_RELEASE_BLOCKER, _FIXED_INTERNAL_BLOCKER}:
            raise ValueError("empirical blocker is not an allowlisted outward value")
        object.__setattr__(
            self,
            "failure_diagnostic",
            canonical_empirical_diagnostic(self.failure_diagnostic),
        )
        if self.outcome is PrivateValidationOutcome.WATCH and not empirical_observation_is_unknown(
            self.failure_diagnostic
        ):
            raise ValueError("WATCH cannot carry a failure diagnostic")

    def as_dict(self) -> dict[str, object]:
        terminal = self.terminal
        result: dict[str, object] = {
            "blocker": self.blocker,
            "outcome": self.outcome.value,
            "schema_version": 1,
            "trading_enabled": False,
        }
        if self.blocker is not None:
            result.update(empirical_observation_dict(self.failure_diagnostic))
        if terminal is None:
            result["terminal"] = None
            return result
        core_relative = terminal.core_spy_relative_return
        lean_relative = terminal.lean_spy_relative_return
        if terminal.core_holdout is not None and core_relative is None:
            raise ValueError("core terminal metrics are incomplete")
        if terminal.lean_holdout is not None and lean_relative is None:
            raise ValueError("LEAN terminal metrics are incomplete")
        result["terminal"] = {
            "commitment_digest": terminal.commitment_digest,
            "core": None
            if terminal.core_holdout is None
            else {
                "completed_round_trips": terminal.core_holdout.completed_round_trips,
                "maximum_drawdown": canonical_real_data_decimal(
                    terminal.core_holdout.maximum_drawdown
                ),
                "net_return": canonical_real_data_decimal(terminal.core_holdout.net_return),
                "spy_relative_return": canonical_real_data_decimal(cast(Decimal, core_relative)),
                "turnover": canonical_real_data_decimal(terminal.core_holdout.turnover),
            },
            "lean": None
            if terminal.lean_holdout is None
            else {
                "completed_round_trips": terminal.lean_holdout.completed_round_trips,
                "maximum_drawdown": canonical_real_data_decimal(
                    terminal.lean_holdout.maximum_drawdown
                ),
                "net_return": canonical_real_data_decimal(terminal.lean_holdout.net_return),
                "spy_relative_return": canonical_real_data_decimal(cast(Decimal, lean_relative)),
                "turnover": canonical_real_data_decimal(terminal.lean_holdout.turnover),
            },
            "reconciliation": terminal.reconciliation.status.value,
            "reconciliation_case_digest": terminal.reconciliation.case_digest,
        }
        return result


class EmpiricalRunController:
    """Execute exactly one fixed acquire/select/release/validate lifecycle."""

    __slots__ = ("_plan", "_service", "_started")
    _plan: SelectionAcquisitionPlan
    _service: DeferredRealDataValidation
    _started: bool

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("EmpiricalRunController must be issued by application composition")

    def run(self) -> EmpiricalRunEvidence:
        if self._started:
            return EmpiricalRunEvidence(
                PrivateValidationOutcome.REJECT,
                _FIXED_INTERNAL_BLOCKER,
            )
        self._started = True
        try:
            bundle = self._service.acquire_bulk_after_probe(self._plan)
            selection = self._service.prepare_pre_holdout_selection(bundle=bundle)
        except DeferredRealDataValidationFailure as error:
            try:
                candidate = (
                    object.__getattribute__(error, "observation")
                    if type(error) is DeferredRealDataValidationFailure
                    else None
                )
            except BaseException:
                candidate = None
            diagnostic = canonical_empirical_diagnostic(candidate)
            return EmpiricalRunEvidence(
                PrivateValidationOutcome.REJECT,
                _FIXED_PRE_RELEASE_BLOCKER,
                diagnostic,
            )
        except BaseException:
            return EmpiricalRunEvidence(
                PrivateValidationOutcome.REJECT,
                _FIXED_PRE_RELEASE_BLOCKER,
            )
        try:
            release = self._service.release_holdout_once(selection)
            terminal = self._service.validate_released_holdout(
                selection=selection,
                release=release,
            )
        except BaseException:
            return EmpiricalRunEvidence(
                PrivateValidationOutcome.REJECT,
                _FIXED_INTERNAL_BLOCKER,
            )
        return EmpiricalRunEvidence(
            terminal.outcome,
            None if terminal.outcome is PrivateValidationOutcome.WATCH else _FIXED_INTERNAL_BLOCKER,
            unknown_empirical_observation(),
            terminal,
        )


def _compose_empirical_run_controller(
    service: DeferredRealDataValidation,
    *,
    generation_id: str,
    probe_summary_digest: str,
    budget: AcquisitionBudget,
) -> EmpiricalRunController:
    """Private composition seam used only with adapter-derived live admission."""
    if type(service) is not DeferredRealDataValidation:
        raise TypeError("service must be an issued DeferredRealDataValidation")
    plan = SelectionAcquisitionPlan(generation_id, probe_summary_digest, budget)
    controller = object.__new__(EmpiricalRunController)
    controller._service = service
    controller._plan = plan
    controller._started = False
    return controller


__all__ = ("EmpiricalRunController", "EmpiricalRunEvidence")
