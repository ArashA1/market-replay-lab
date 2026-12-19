"""Adversarial tests for generic provenance, revision, and point-in-time contracts."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from itertools import permutations
from typing import Any, cast

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentHash,
    ContentHashAlgorithm,
    ContentIdentity,
    ExactContentDuplicate,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedObservation,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
    RevisionCollection,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
    RevisionSelection,
    RevisionValidation,
    SourceReference,
    TimestampFact,
    select_observations_at,
    select_point_in_time,
    select_revision_at,
    validate_revision_collection,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    InstrumentId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    SourceId,
    VersionRef,
)
from ai_trading_lab.domain.temporal import (
    EffectiveTimeRange,
    TimestampQuality,
    TimestampRole,
    UtcTimestamp,
)


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, hour, tzinfo=UTC))


def _availability(source_hour: int = 10, ingested_hour: int = 11) -> Availability:
    return Availability(_timestamp(source_hour), TimestampQuality.KNOWN, _timestamp(ingested_hour))


def _knowledge(
    *,
    source_hour: int = 10,
    ingested_hour: int = 11,
    parsed_hour: int = 12,
    recorded_hour: int = 13,
) -> KnowledgeTimeline:
    return KnowledgeTimeline(
        _availability(source_hour, ingested_hour),
        _timestamp(parsed_hour),
        _timestamp(recorded_hour),
    )


def _query(
    *,
    source_hour: int = 10,
    ingested_hour: int = 11,
    revision_hour: int = 12,
    parsed_hour: int = 12,
    recorded_hour: int = 13,
    effective_hour: int = 9,
) -> PointInTimeQuery:
    return PointInTimeQuery(
        KnowledgeCutoffs(
            _timestamp(source_hour),
            _timestamp(ingested_hour),
            _timestamp(revision_hour),
            _timestamp(parsed_hour),
            _timestamp(recorded_hour),
        ),
        _timestamp(effective_hour),
    )


def _content() -> ContentIdentity:
    return ContentIdentity.from_bytes(b'{"fixture":true}')


def _provenance(
    *, raw_source_hour: int = 10, raw_ingested_hour: int = 11, raw_recorded_hour: int = 11
) -> NormalizedProvenance:
    return NormalizedProvenance(
        ProvenanceId("normalized-provenance-1"),
        (
            RawArtifactReference(
                RawArtifactId("raw-1"),
                _content(),
                _availability(raw_source_hour, raw_ingested_hour),
                _timestamp(raw_recorded_hour),
            ),
        ),
        VersionRef("schema-v1"),
        VersionRef("serialization-v1"),
        VersionRef("normalizer-v1"),
    )


def _revision(
    version: str = "v1",
    *,
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    available_hour: int = 10,
) -> RevisionMetadata:
    return RevisionMetadata(
        kind,
        VersionRef(version),
        VersionRef(predecessor) if predecessor is not None else None,
        _timestamp(available_hour),
    )


def _observation(
    observation_id: str = "observation-1",
    *,
    lineage: str = "lineage-1",
    revision: RevisionMetadata | None = None,
    knowledge: KnowledgeTimeline | None = None,
    effective_time: EffectiveTimeRange | None = None,
    provenance: NormalizedProvenance | None = None,
) -> NormalizedObservation:
    return NormalizedObservation(
        NormalizedObservationId(observation_id),
        ObservationLineageId(lineage),
        "generic-record",
        provenance or _provenance(),
        knowledge or _knowledge(),
        effective_time or EffectiveTimeRange(_timestamp(9), _timestamp(17)),
        revision or _revision(),
        QualityAssessment(QualityStatus.ACCEPTED),
    )


def test_content_identity_is_exact_sha256_and_length() -> None:
    identity = ContentIdentity.from_bytes(b"abc")

    assert identity.content_hash == ContentHash(
        ContentHashAlgorithm.SHA256,
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    )
    assert identity.byte_length == 3

    with pytest.raises(TypeError, match="bytes"):
        ContentIdentity.from_bytes(cast(Any, bytearray(b"abc")))


def test_raw_artifact_keeps_source_provenance_and_timestamp_facts() -> None:
    artifact = RawArtifact(
        RawArtifactId("raw-1"),
        ProvenanceId("raw-provenance-1"),
        SourceReference(SourceId("source-1"), "https://example.test/item?public=true"),
        _content(),
        _availability(),
        _timestamp(12),
        QualityAssessment(QualityStatus.ACCEPTED),
        (TimestampFact(TimestampRole.SOURCE_PUBLISHED_AT, _timestamp(9), TimestampQuality.KNOWN),),
    )

    assert artifact.content == _content()
    assert artifact.source.source_id == SourceId("source-1")
    assert RawArtifactReference.from_artifact(artifact) == RawArtifactReference(
        artifact.artifact_id,
        artifact.content,
        artifact.availability,
        artifact.recorded_at,
    )

    with pytest.raises(ValueError, match="recorded_at"):
        replace(artifact, recorded_at=_timestamp(10))
    with pytest.raises(TypeError, match="RawArtifact"):
        RawArtifactReference.from_artifact(cast(Any, "raw-1"))


def test_normalized_observation_cannot_predate_contributing_raw_evidence() -> None:
    cases = (
        (
            _provenance(raw_source_hour=12, raw_ingested_hour=12, raw_recorded_hour=12),
            _knowledge(source_hour=11, ingested_hour=12, parsed_hour=12, recorded_hour=13),
            "source_available_at",
        ),
        (
            _provenance(raw_source_hour=10, raw_ingested_hour=12, raw_recorded_hour=12),
            _knowledge(source_hour=10, ingested_hour=11, parsed_hour=12, recorded_hour=13),
            "ingested_at",
        ),
        (
            _provenance(raw_source_hour=10, raw_ingested_hour=11, raw_recorded_hour=14),
            _knowledge(source_hour=10, ingested_hour=11, parsed_hour=12, recorded_hour=13),
            "recorded_at",
        ),
    )

    for provenance, knowledge, expected_error in cases:
        with pytest.raises(ValueError, match=expected_error):
            _observation(
                provenance=provenance,
                knowledge=knowledge,
                revision=_revision(available_hour=12),
            )


@pytest.mark.parametrize(
    "reference",
    [
        "https://user:password@example.test/item",
        "https://example.test/item?api_key=secret",
        "https://example.test/item?access_token=secret",
        "https://example.test/item?signature=secret",
        "https://example.test/item?authorization=Bearer+secret",
        "https://example.test/item?auth%5Ftoken=secret",
        "https://example.test/item?X-Goog-Signature=secret",
        "https://example.test/item?access%2Dtoken=secret",
        "https://example.test/item?api%252Dkey=secret",
        "https://example.test/item?api%2525252525252525252Dkey=secret",
        "https://example.test/item?apiKey=secret",
        "https://example.test/item?pass-word=secret",
        "https://example.test/item?pass_word=secret",
        "https://example.test/item?accessKey=secret",
        "https://example.test/item?keyId=secret",
        "https://example.test/item?AWSAccessKeyId=secret",
        "https://example.test/item?auth_token",
        "https://example.test/item?auth%255Ftoken",
        "https://example.test/item?AWSAccessKeyId",
        "https://example.test/item#auth_token=secret",
        "https://example.test/item#section?X-Goog-Signature=secret",
        "https://example.test/item?auth_token=secret?document=public",
        "https://%75ser%3Apassword@example.test/item",
        "https%3A%2F%2Fuser%3Apassword%40example.test%2Fitem",
        "https://example.test/item?redirect=https%3A%2F%2Fuser%3Apassword%40private.test%2Fpath",
        "https://example.test/item?redirect=https%253A%252F%252Fuser%253Apassword%2540private.test%252Fpath",
        "https://example.test/item?redirect=https%3A%2F%2Fuser%20%3Apassword%40private.test%2Fpath",
        "https://example.test/item?redirect=https%3A%2F%2Fuser%09%3Apassword%40private.test%2Fpath",
        "https://example.test/item?redirect=https%3A%2F%2Fuser%0A%3Apassword%40private.test%2Fpath",
        "https://example.test/item?redirect=https%3A%2F%2Fuser%0D%3Apassword%40private.test%2Fpath",
        "https://example.test/item%00public",
        "https://example.test/item%C2%85public",
        "https://example.test/item%C2%9Bpublic",
        "https://example.test/item%25C2%2585public",
        "https:user:pass@example.test/path",
        "https:/user:pass@example.test/path",
        "https://///user:pass@example.test/path",
        r"https:\\user:pass@example.test/path",
        "https:/\\user:pass@example.test/path",
        r"\\user:pass@example.test/path",
        "https://example.test/item?redirect=https%3A%252Fuser%3Apass%40private.test%2Fpath",
        "https://example.test/item?redirect=https%3A%255C%255Cuser%3Apass%40private.test%2Fpath",
        "https://example.test/item#token:material",
        "https://example.test/item#meta[tokenvalue2]:material",
        "https://example.test/item;access_token=material",
        "https://example.test/item;meta[authorizationcode]=material",
        "https://example.test/item;access_token",
        "https://example.test/item;authorizationcode",
        "https://example.test/item;passkey",
        "https://example.test/item\nBearer secret",
    ],
)
def test_source_references_reject_credentials_and_authority_material(reference: str) -> None:
    with pytest.raises(ValueError):
        SourceReference(SourceId("source-1"), reference)


@pytest.mark.parametrize(
    "parameter_name",
    [
        "authorizationcode",
        "authorizationcode2",
        "tokenvalue2",
        "accesskeyvalue",
        "secretkeyvalue",
        "clientkeyvalue",
        "privatekeyvalue",
        "oauthkeyvalue",
        "sessionkeyvalue",
        "meta_authorizationcode",
        "meta.authorizationcode2",
        "meta[tokenvalue2]",
        "meta-accesskeyvalue",
        "meta_secretkeyvalue",
        "meta-clientkeyvalue",
        "clientsecretvalue",
        "sessiontokenvalue",
        "dbpasswordvalue",
        "oauthcredentialvalue",
        "requestsignaturevalue",
        "myauthorizationcode",
        "myclientkeyvalue",
        "accesscode",
        "accessvalue",
        "authcode",
        "authvalue2",
        "passcode",
        "passphrase",
        "passvalue",
        "passkey",
        "passkey2",
        "passkeyvalue",
        "meta_passkey",
        "sigcode",
        "sigcode2",
        "meta_sigcode",
        "sigkey",
        "sigvalue",
        "clientsecret",
        "sessiontoken",
        "privatekey",
        "dbpassword",
        "oauthcredential",
        "requestsignature",
        "token2",
        "signature2",
        "password2",
        "accesskeyid2",
        "client%73ecret",
        "session%74oken",
        "private%6Bey",
        "db%70assword",
        "oauth%63redential",
        "request%73ignature",
        "token%32",
        "signature%32",
        "password%32",
        "accesskeyid%32",
        "client%2573ecret",
        "session%2574oken",
        "private%256Bey",
        "db%2570assword",
        "oauth%2563redential",
        "request%2573ignature",
        "token%2532",
        "signature%2532",
        "password%2532",
        "accesskeyid%2532",
        "authorization%2563ode",
        "authorization%252563ode2",
        "token%2576alue2",
        "access%256Beyvalue",
        "secret%256Beyvalue",
        "client%256Beyvalue",
        "private%25256Beyvalue",
        "meta%255Fauthorization%252563ode2",
    ],
)
@pytest.mark.parametrize("delimiter", ["?", "#"])
def test_source_reference_rejects_compound_and_numeric_secret_names(
    parameter_name: str, delimiter: str
) -> None:
    with pytest.raises(ValueError, match="secret-bearing parameter"):
        SourceReference(
            SourceId("source-1"),
            f"https://example.test/item{delimiter}{parameter_name}=material",
        )


def test_source_reference_accepts_inert_public_identifiers_and_fragments() -> None:
    references = tuple(
        SourceReference(SourceId("source-1"), value)
        for value in (
            "https://example.test/item?document=annual-report#page-4",
            "https://example.test/item?monkeyId=42",
            "https://example.test/item#authentication",
            "https://example.test/item#auth_token",
            "https://example.test/item?redirect=https%3A%2F%2Fpublic.test%2Fpath",
            "https://example.test/item?monkeyid=42",
            "https://example.test/item?monkeyid2=42",
            "https://example.test/item?hockey=league",
            "https://example.test/item?turnkey=public",
            "https://example.test/item#clientsecret",
            "https://example.test/item#client%73ecret",
            "https://example.test/item#authorizationcode",
            "https://example.test/item#tokenvalue2",
            "https://example.test/item?meta_monkeyid=42",
            "https://example.test/item?meta.monkeyid2=42",
            "https://example.test/item?meta[hockey]=league",
            "https://example.test/item?meta-turnkey=public",
            "https://example.test/item?author=public",
            "https://example.test/item?authority=public",
            "https://example.test/item?authenticity=public",
            "https://example.test/item?signal=public",
            "https://example.test/item?sigma=public",
            "https://example.test/item#page:4",
            "https://example.test/item;edition=annual",
            "https://example.test/item#section;auth_token",
        )
    )

    assert references[0].source_reference.endswith("#page-4")
    assert references[1].source_reference.endswith("monkeyId=42")
    assert references[2].source_reference.endswith("#authentication")
    assert references[3].source_reference.endswith("#auth_token")
    assert references[4].source_reference.endswith("public.test%2Fpath")
    assert references[5].source_reference.endswith("monkeyid=42")
    assert references[6].source_reference.endswith("monkeyid2=42")
    assert references[7].source_reference.endswith("hockey=league")
    assert references[8].source_reference.endswith("turnkey=public")
    assert references[9].source_reference.endswith("#clientsecret")
    assert references[10].source_reference.endswith("#client%73ecret")
    assert references[11].source_reference.endswith("#authorizationcode")
    assert references[12].source_reference.endswith("#tokenvalue2")
    assert references[13].source_reference.endswith("meta_monkeyid=42")
    assert references[14].source_reference.endswith("meta.monkeyid2=42")
    assert references[15].source_reference.endswith("meta[hockey]=league")
    assert references[16].source_reference.endswith("meta-turnkey=public")
    assert references[17].source_reference.endswith("author=public")
    assert references[18].source_reference.endswith("authority=public")
    assert references[19].source_reference.endswith("authenticity=public")
    assert references[20].source_reference.endswith("signal=public")
    assert references[21].source_reference.endswith("sigma=public")
    assert references[22].source_reference.endswith("#page:4")
    assert references[23].source_reference.endswith(";edition=annual")
    assert references[24].source_reference.endswith("#section;auth_token")


def test_normalized_provenance_requires_exact_raw_lineage_and_all_versions() -> None:
    provenance = _provenance()

    assert provenance.schema_version == VersionRef("schema-v1")
    assert provenance.serialization_version == VersionRef("serialization-v1")
    assert provenance.normalizer_version == VersionRef("normalizer-v1")

    with pytest.raises(ValueError, match="at least one"):
        NormalizedProvenance(
            ProvenanceId("provenance-2"),
            (),
            VersionRef("schema-v1"),
            VersionRef("serialization-v1"),
            VersionRef("normalizer-v1"),
        )
    with pytest.raises(ValueError, match="repeat"):
        NormalizedProvenance(
            ProvenanceId("provenance-2"),
            (
                RawArtifactReference(
                    RawArtifactId("raw-1"), _content(), _availability(), _timestamp(11)
                ),
            )
            * 2,
            VersionRef("schema-v1"),
            VersionRef("serialization-v1"),
            VersionRef("normalizer-v1"),
        )


def test_effective_time_filter_is_separate_from_knowledge_eligibility() -> None:
    observation = _observation(effective_time=EffectiveTimeRange(_timestamp(14), _timestamp(17)))
    query = _query(effective_hour=9)

    assert query.knowledge_cutoffs.includes(observation.knowledge, observation.revision)
    assert not observation.is_eligible(query)
    selection = select_point_in_time((observation,), query)
    assert selection.observations == ()
    assert selection.unresolved_conflicts == ()


def test_orphan_non_original_revision_is_never_standalone_eligible() -> None:
    orphan = _observation(
        "orphan-correction",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="missing-v1"),
    )

    assert not orphan.is_eligible(_query())
    selection = select_revision_at(RevisionCollection(orphan.lineage_id, (orphan,)), _query())
    assert selection.observation is None
    assert selection.unresolved_conflict is not None
    assert selection.unresolved_conflict.kind is RevisionConflictKind.MALFORMED


def test_observation_and_conflict_status_reject_revision_after_recording() -> None:
    late_revision = _revision("late-v1", available_hour=20)

    with pytest.raises(ValueError, match="revision_available_at must not be after recorded_at"):
        _observation("late-observation", revision=late_revision)

    first = _observation("conflict-first")
    second = _observation("conflict-second")
    with pytest.raises(ValueError, match="revision_available_at must not be after recorded_at"):
        ObservationConflict(
            ConflictId("late-conflict-status"),
            (
                ObservationConflictEvidence.from_observation(first),
                ObservationConflictEvidence.from_observation(second),
            ),
            ConflictStatus.UNRESOLVED,
            "Late status revision is causally invalid.",
            _knowledge(),
            late_revision,
            (InstrumentId("instrument-1"),),
        )


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        (_query(source_hour=9), "source availability"),
        (_query(ingested_hour=10), "local ingestion"),
        (_query(revision_hour=9), "revision availability"),
        (_query(parsed_hour=11), "normalized parsing"),
        (_query(recorded_hour=12), "recording"),
    ],
)
def test_point_in_time_selection_rejects_every_future_knowledge_fact(
    query: PointInTimeQuery, reason: str
) -> None:
    observation = _observation()

    assert not observation.is_eligible(query), reason
    selection = select_point_in_time((observation,), query)
    assert selection.observations == ()
    assert selection.unresolved_conflicts == ()


def test_public_point_in_time_selection_preserves_visible_branch_conflict() -> None:
    original = _observation("original", revision=_revision("v1"))
    branch_a = _observation(
        "branch-a",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="v1", available_hour=11),
    )
    branch_b = _observation(
        "branch-b",
        revision=_revision(
            "v3", kind=RevisionKind.RESTATEMENT, predecessor="v1", available_hour=11
        ),
    )

    selection = select_point_in_time(
        (branch_b, original, branch_a),
        _query(revision_hour=20, parsed_hour=20, recorded_hour=20),
    )

    assert selection.observations == ()
    assert len(selection.unresolved_conflicts) == 1
    assert selection.unresolved_conflicts[0].kind is RevisionConflictKind.BRANCH


def test_future_revision_cannot_leak_into_historical_selection() -> None:
    original = _observation("observation-original", revision=_revision("v1", available_hour=10))
    correction = _observation(
        "observation-correction",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="v1", available_hour=15),
        knowledge=_knowledge(parsed_hour=15, recorded_hour=16),
    )
    collection = RevisionCollection(ObservationLineageId("lineage-1"), (original, correction))

    selection = select_revision_at(collection, _query())

    assert selection.observation is original
    assert selection.unresolved_conflict is None


def test_future_malformed_topology_does_not_change_historical_selection() -> None:
    original = _observation("original", revision=_revision("v1", available_hour=10))
    future_branch_a = _observation(
        "future-branch-a",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="v1", available_hour=20),
        knowledge=_knowledge(source_hour=20, ingested_hour=21, parsed_hour=22, recorded_hour=23),
    )
    future_branch_b = _observation(
        "future-branch-b",
        revision=_revision(
            "v3", kind=RevisionKind.RESTATEMENT, predecessor="v1", available_hour=20
        ),
        knowledge=_knowledge(source_hour=20, ingested_hour=21, parsed_hour=22, recorded_hour=23),
    )
    collection = RevisionCollection(
        ObservationLineageId("lineage-1"), (original, future_branch_b, future_branch_a)
    )

    audit = validate_revision_collection(collection)
    historical = select_revision_at(collection, _query())
    grouped = select_observations_at(collection.versions, _query())

    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.kind is RevisionConflictKind.BRANCH
    assert historical.observation is original
    assert historical.unresolved_conflict is None
    assert grouped.observations == (original,)
    assert grouped.unresolved_conflicts == ()


def test_revision_lifecycle_preserves_linear_versions_and_retractions() -> None:
    original = _observation("observation-original", revision=_revision("v1", available_hour=10))
    correction = _observation(
        "observation-correction",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="v1", available_hour=12),
    )
    retraction = _observation(
        "observation-retraction",
        revision=_revision("v3", kind=RevisionKind.RETRACTION, predecessor="v2", available_hour=13),
    )
    collection = RevisionCollection(
        ObservationLineageId("lineage-1"), (original, correction, retraction)
    )

    validation = validate_revision_collection(collection)
    selection = select_revision_at(collection, _query(revision_hour=13))

    assert validation.history == (original, correction, retraction)
    assert selection.observation is None
    assert selection.retracted


def test_revision_result_states_reject_mutable_ill_typed_and_contradictory_values() -> None:
    observation = _observation("result-state")

    with pytest.raises(TypeError, match="history must be a tuple"):
        RevisionValidation(cast(Any, [observation]), None)
    with pytest.raises(TypeError, match="retracted must be a bool"):
        RevisionSelection(None, retracted=cast(Any, "yes"))

    original = _observation("result-original", revision=_revision("result-v1"))
    branch_a = _observation(
        "result-branch-a",
        revision=_revision("result-v2", kind=RevisionKind.CORRECTION, predecessor="result-v1"),
    )
    branch_b = _observation(
        "result-branch-b",
        revision=_revision("result-v3", kind=RevisionKind.RESTATEMENT, predecessor="result-v1"),
    )
    conflict = validate_revision_collection(
        RevisionCollection(original.lineage_id, (original, branch_a, branch_b))
    ).unresolved_conflict
    assert conflict is not None

    with pytest.raises(ValueError, match="at most one"):
        RevisionSelection(None, conflict, retracted=True)


@pytest.mark.parametrize(
    "collection, expected_kind",
    [
        (
            RevisionCollection(
                ObservationLineageId("lineage-1"),
                (
                    _observation("original", revision=_revision("v1")),
                    _observation(
                        "missing",
                        revision=_revision(
                            "v2", kind=RevisionKind.CORRECTION, predecessor="missing"
                        ),
                    ),
                ),
            ),
            RevisionConflictKind.MISSING_PREDECESSOR,
        ),
        (
            RevisionCollection(
                ObservationLineageId("lineage-1"),
                (
                    _observation("original", revision=_revision("v1")),
                    _observation(
                        "branch-a",
                        revision=_revision(
                            "v2", kind=RevisionKind.CORRECTION, predecessor="v1", available_hour=11
                        ),
                    ),
                    _observation(
                        "branch-b",
                        revision=_revision(
                            "v3", kind=RevisionKind.RESTATEMENT, predecessor="v1", available_hour=11
                        ),
                    ),
                ),
            ),
            RevisionConflictKind.BRANCH,
        ),
        (
            RevisionCollection(
                ObservationLineageId("lineage-1"),
                (
                    _observation("original", revision=_revision("v1")),
                    _observation(
                        "cycle-a",
                        revision=_revision(
                            "v2", kind=RevisionKind.CORRECTION, predecessor="v3", available_hour=12
                        ),
                    ),
                    _observation(
                        "cycle-b",
                        revision=_revision(
                            "v3", kind=RevisionKind.RESTATEMENT, predecessor="v2", available_hour=12
                        ),
                    ),
                ),
            ),
            RevisionConflictKind.CYCLE,
        ),
        (
            RevisionCollection(
                ObservationLineageId("lineage-1"),
                (
                    _observation("original-a", revision=_revision("v1")),
                    _observation("original-b", revision=_revision("v2")),
                ),
            ),
            RevisionConflictKind.MALFORMED,
        ),
    ],
)
def test_revision_collection_returns_explicit_conflicts_for_unsafe_histories(
    collection: RevisionCollection, expected_kind: RevisionConflictKind
) -> None:
    validation = validate_revision_collection(collection)
    selection = select_revision_at(
        collection, _query(revision_hour=20, parsed_hour=20, recorded_hour=20)
    )

    assert validation.history is None
    assert validation.unresolved_conflict is not None
    assert validation.unresolved_conflict.kind is expected_kind
    assert selection.observation is None
    assert selection.unresolved_conflict == validation.unresolved_conflict


def test_lineage_mismatch_returns_canonical_malformed_conflict_without_raising() -> None:
    mismatched = _observation("mismatched", lineage="different-lineage")
    collection = RevisionCollection(ObservationLineageId("declared-lineage"), (mismatched,))

    audit = validate_revision_collection(collection)
    selection = select_revision_at(collection, _query())

    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.kind is RevisionConflictKind.MALFORMED
    assert audit.unresolved_conflict.visible_versions == (mismatched,)
    assert selection.unresolved_conflict == audit.unresolved_conflict


def test_duplicate_version_conflict_is_canonical_for_every_permutation() -> None:
    original = _observation("original", revision=_revision("v1"))
    duplicate_a = _observation(
        "duplicate-a",
        revision=_revision("v2", kind=RevisionKind.CORRECTION, predecessor="v1"),
    )
    duplicate_b = _observation(
        "duplicate-b",
        revision=_revision("v2", kind=RevisionKind.RESTATEMENT, predecessor="v1"),
    )
    conflicts = tuple(
        validate_revision_collection(
            RevisionCollection(ObservationLineageId("lineage-1"), candidate)
        ).unresolved_conflict
        for candidate in permutations((original, duplicate_a, duplicate_b))
    )

    assert conflicts[0] is not None
    assert all(conflict == conflicts[0] for conflict in conflicts)


def test_conflicts_and_data_records_are_immutable() -> None:
    observation = _observation()
    conflict = ObservationConflict(
        ConflictId("conflict-1"),
        (
            ObservationConflictEvidence.from_observation(observation),
            ObservationConflictEvidence.from_observation(_observation("observation-2")),
        ),
        ConflictStatus.UNRESOLVED,
        "Conflicting sources retained.",
        _knowledge(),
        _revision("conflict-v1"),
        (InstrumentId("bbb"), InstrumentId("aaa")),
    )

    assert ExactContentDuplicate(
        RawArtifactId("raw-1"), RawArtifactId("raw-2"), _content().content_hash
    )
    assert hash(observation) == hash(_observation())
    assert not hasattr(observation, "__dict__")
    assert conflict.affected_instrument_ids == (InstrumentId("aaa"), InstrumentId("bbb"))
    with pytest.raises(ValueError, match="must not be empty"):
        replace(conflict, affected_instrument_ids=())
    with pytest.raises(TypeError, match="must be a tuple"):
        replace(conflict, affected_instrument_ids=cast(Any, [InstrumentId("aaa")]))
    with pytest.raises(TypeError, match="only InstrumentId"):
        replace(conflict, affected_instrument_ids=cast(Any, (InstrumentId("aaa"), "bbb")))
    with pytest.raises(ValueError, match="must not contain duplicates"):
        replace(conflict, affected_instrument_ids=(InstrumentId("aaa"), InstrumentId("aaa")))
    with pytest.raises(FrozenInstanceError):
        conflict.status = ConflictStatus.RESOLVED  # type: ignore[misc]


@pytest.mark.parametrize(
    "role",
    [
        TimestampRole.AVAILABLE_AT,
        TimestampRole.INGESTED_AT,
        TimestampRole.PARSED_AT,
        TimestampRole.ALERTED_AT,
        TimestampRole.RECORDED_AT,
        TimestampRole.DECISION_AT,
    ],
)
def test_raw_artifact_rejects_local_pipeline_timestamp_roles(role: TimestampRole) -> None:
    with pytest.raises(ValueError, match="local pipeline roles"):
        RawArtifact(
            RawArtifactId("raw-local-role"),
            ProvenanceId("raw-provenance-local-role"),
            SourceReference(SourceId("source-1"), "https://example.test/public-item"),
            _content(),
            _availability(),
            _timestamp(12),
            QualityAssessment(QualityStatus.ACCEPTED),
            (TimestampFact(role, _timestamp(9), TimestampQuality.KNOWN),),
        )


def test_quality_assessment_rejects_silent_error_acceptance() -> None:
    error = QualityFinding("bad-data", QualitySeverity.ERROR, "Malformed source data")

    with pytest.raises(ValueError, match="accepted"):
        QualityAssessment(QualityStatus.ACCEPTED, (error,))
