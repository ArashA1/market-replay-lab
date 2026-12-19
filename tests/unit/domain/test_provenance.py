"""Tests for lightweight provenance and evidence references."""

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from ai_trading_lab.domain.identifiers import EvidenceId, ProvenanceId
from ai_trading_lab.domain.provenance import EvidenceRef, ProvenanceRef


def _provenance() -> ProvenanceRef:
    return ProvenanceRef(
        provenance_id=ProvenanceId("provenance-001"),
        source="internal-research",
        source_reference="artifact-001",
    )


def test_provenance_reference_preserves_source_identity() -> None:
    provenance = _provenance()

    assert provenance.provenance_id == ProvenanceId("provenance-001")
    assert provenance.source == "internal-research"
    assert provenance.source_reference == "artifact-001"


@pytest.mark.parametrize(
    "reference",
    [
        "https://example.test/item?auth_token=secret",
        "https://example.test/item?pass-word=secret",
        "https://example.test/item?pass_word=secret",
        "https://example.test/item?accessKey=secret",
        "https://example.test/item?keyId=secret",
        "https://example.test/item?AWSAccessKeyId=secret",
        "https://example.test/item?auth_token",
        "https://example.test/item?auth%255Ftoken",
        "https://example.test/item?AWSAccessKeyId",
        "https://example.test/item#X-Goog-Signature=secret",
        "https://example.test/item?public=true?auth%255Ftoken=secret",
        "https://%75ser%3Apassword@example.test/item",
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
    ],
)
def test_legacy_provenance_reference_uses_shared_secret_policy(reference: str) -> None:
    with pytest.raises(ValueError):
        ProvenanceRef(ProvenanceId("provenance-001"), "source", reference)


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
def test_legacy_provenance_rejects_compound_and_numeric_secret_names(
    parameter_name: str, delimiter: str
) -> None:
    with pytest.raises(ValueError, match="secret-bearing parameter"):
        ProvenanceRef(
            ProvenanceId("provenance-001"),
            "source",
            f"https://example.test/item{delimiter}{parameter_name}=material",
        )


def test_legacy_provenance_reference_preserves_harmless_public_reference() -> None:
    references = tuple(
        ProvenanceRef(ProvenanceId("provenance-001"), "source", value)
        for value in (
            "https://example.test/report?document=annual#page-4",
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


@pytest.mark.parametrize("field", ["source", "source_reference"])
@pytest.mark.parametrize("invalid", ["", " ", " leading", "trailing "])
def test_provenance_text_rejects_empty_or_surrounding_whitespace(field: str, invalid: str) -> None:
    values = {
        "provenance_id": ProvenanceId("provenance-001"),
        "source": "internal-research",
        "source_reference": "artifact-001",
    }
    values[field] = invalid

    with pytest.raises(ValueError):
        ProvenanceRef(**cast(Any, values))


def test_provenance_reference_rejects_untyped_fields() -> None:
    with pytest.raises(TypeError):
        ProvenanceRef(cast(Any, "provenance-001"), "source", "artifact-001")
    with pytest.raises(TypeError):
        ProvenanceRef(ProvenanceId("provenance-001"), cast(Any, 1), "artifact-001")
    with pytest.raises(TypeError):
        ProvenanceRef(ProvenanceId("provenance-001"), "source", cast(Any, 1))


def test_evidence_reference_requires_typed_identity_and_provenance() -> None:
    reference = EvidenceRef(EvidenceId("evidence-001"), _provenance())

    assert reference.evidence_id == EvidenceId("evidence-001")
    assert reference.provenance == _provenance()

    with pytest.raises(TypeError):
        EvidenceRef(cast(Any, "evidence-001"), _provenance())
    with pytest.raises(TypeError):
        EvidenceRef(EvidenceId("evidence-001"), cast(Any, "provenance-001"))


def test_provenance_and_evidence_refs_are_frozen_slotted_and_hashable() -> None:
    reference = EvidenceRef(EvidenceId("evidence-001"), _provenance())

    assert hash(reference) == hash(EvidenceRef(EvidenceId("evidence-001"), _provenance()))
    assert not hasattr(reference, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        reference.evidence_id = EvidenceId("evidence-002")  # type: ignore[misc]
