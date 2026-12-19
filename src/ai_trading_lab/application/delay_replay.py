"""Pure local orchestration for saved-event delay replay."""

from __future__ import annotations

from ai_trading_lab.domain.delay_replay import (
    REQUIRED_DELAY_SECONDS,
    DelayReplayDecision,
    DelayReplayManifest,
    DelayReplayOffsetResult,
    DelayReplayResult,
    DelayReplaySelectionContext,
    SavedEventReferenceSet,
    observation_history_exclusions,
)


def replay_saved_event(
    reference_set: SavedEventReferenceSet,
    manifest: DelayReplayManifest,
) -> DelayReplayResult:
    """Report point-in-time references and one-side costs with no external I/O or trading path."""
    if not isinstance(reference_set, SavedEventReferenceSet):
        raise TypeError("reference_set must be a SavedEventReferenceSet")
    if not isinstance(manifest, DelayReplayManifest):
        raise TypeError("manifest must be a DelayReplayManifest")
    reference_set.validate()
    manifest.validate()
    if reference_set.event_id != manifest.event_id:
        raise ValueError("reference_set and manifest must identify the same event")
    if reference_set.event_as_of != manifest.event_as_of:
        raise ValueError("reference_set and manifest must retain the same event_as_of")

    offsets: list[DelayReplayOffsetResult] = []
    for delay_seconds in REQUIRED_DELAY_SECONDS:
        observations = tuple(
            observation
            for observation in reference_set.observations
            if observation.delay_seconds == delay_seconds
        )
        exclusions_by_observation = observation_history_exclusions(observations, manifest)
        selection_context = DelayReplaySelectionContext(manifest, observations)
        decisions: list[DelayReplayDecision] = []
        for observation, exclusions in zip(observations, exclusions_by_observation, strict=True):
            estimate = (
                manifest.cost_policy.estimate(observation.reference_value)
                if not exclusions and observation.reference_value is not None
                else None
            )
            decisions.append(
                DelayReplayDecision(observation, exclusions, estimate, selection_context)
            )
        offsets.append(DelayReplayOffsetResult(delay_seconds, tuple(decisions), selection_context))
    return DelayReplayResult(manifest, reference_set, tuple(offsets))
