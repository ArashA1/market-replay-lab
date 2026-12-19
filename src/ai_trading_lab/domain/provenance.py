"""Shared inert source-reference policy and lightweight provenance references."""

import re
from dataclasses import dataclass
from unicodedata import category as unicode_category
from urllib.parse import unquote_plus, urlsplit

from ai_trading_lab.domain.identifiers import EvidenceId, ProvenanceId


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


_SECRET_NAME_PARTS = frozenset(
    {
        "access",
        "auth",
        "authentication",
        "authorization",
        "credential",
        "credentials",
        "key",
        "pass",
        "passwd",
        "password",
        "secret",
        "sig",
        "signature",
        "signed",
        "token",
    }
)
_SECRET_COLLAPSED_NAMES = frozenset(
    {
        "accesskey",
        "accesskeyid",
        "accesstoken",
        "apikey",
        "authentication",
        "authorization",
        "authtoken",
        "credential",
        "credentials",
        "keyid",
        "passwd",
        "password",
        "secret",
        "signature",
        "signed",
        "token",
        "awsaccesskeyid",
        "xgoogsignature",
    }
)
_SECRET_COMPOUND_MARKERS = (
    "authentication",
    "authorization",
    "credential",
    "credentials",
    "passwd",
    "password",
    "secret",
    "signature",
    "signed",
    "token",
)
_SECRET_DISAMBIGUATED_SHORT_COMPOUNDS = (
    "accesscode",
    "accessvalue",
    "authcode",
    "authvalue",
    "passcode",
    "passphrase",
    "passvalue",
    "sigcode",
    "sigkey",
    "sigvalue",
)
_SECRET_KEY_COMPOUND_PREFIXES = frozenset(
    {
        "access",
        "api",
        "auth",
        "client",
        "encryption",
        "oauth",
        "pass",
        "private",
        "public",
        "secret",
        "session",
        "signing",
        "ssh",
    }
)
_SECRET_KEY_COMPOUNDS = frozenset(
    f"{prefix}{suffix}" for prefix in _SECRET_KEY_COMPOUND_PREFIXES for suffix in ("key", "keyid")
)
_WHATWG_SPECIAL_SCHEME_START = re.compile(
    r"(?<![a-z0-9+.-])(?P<scheme>ftp|http|https|ws|wss):[\\/]*", re.IGNORECASE
)
_WHATWG_PROTOCOL_RELATIVE_START = re.compile(r"[\\/]{2,}")
_URI_REFERENCE_START = re.compile(r"(?:[a-z][a-z0-9+.-]*:)?//", re.IGNORECASE)


def _decode_for_source_reference_policy(value: str) -> str:
    """Decode nested percent encoding to a stable value, with a conservative depth bound."""
    decoded = value
    for _ in range(16):
        next_value = unquote_plus(decoded)
        if next_value == decoded:
            return decoded
        decoded = next_value
    if unquote_plus(decoded) != decoded:
        raise ValueError("source_reference uses excessive nested percent encoding")
    return decoded


def _normalized_parameter_name(value: str) -> tuple[str, tuple[str, ...]]:
    """Normalize separators plus case and digit transitions into semantic word boundaries."""
    decoded = _decode_for_source_reference_policy(value)
    separated = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", decoded)
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", separated)
    separated = re.sub(r"([A-Za-z])([0-9])", r"\1_\2", separated)
    separated = re.sub(r"([0-9])([A-Za-z])", r"\1_\2", separated)
    normalized = re.sub(r"[^a-z0-9]+", "_", separated.casefold()).strip("_")
    parts = tuple(part for part in normalized.split("_") if part)
    return "".join(parts), parts


def _has_secret_name_semantics(value: str) -> bool:
    """Recognize conservative sensitive compounds without matching raw short substrings."""
    return (
        value in _SECRET_NAME_PARTS
        # Prefix recognition includes exact collapsed names and numeric-suffixed variants while
        # keeping ambiguous short words such as raw ``auth`` and ``key`` boundary-only.
        or any(value.startswith(prefix) for prefix in _SECRET_COLLAPSED_NAMES)
        # Long sensitive terms and the narrow approved key compounds remain sensitive when a
        # namespace or payload suffix surrounds them.
        or any(marker in value for marker in _SECRET_COMPOUND_MARKERS)
        or any(marker in value for marker in _SECRET_DISAMBIGUATED_SHORT_COMPOUNDS)
        or any(compound in value for compound in _SECRET_KEY_COMPOUNDS)
    )


def _is_secret_parameter_name(value: str) -> bool:
    _, parts = _normalized_parameter_name(value)
    semantic_parts = tuple(part for part in parts if not part.isdecimal())
    semantic_names = (*semantic_parts, "".join(semantic_parts))
    return any(_has_secret_name_semantics(name) for name in semantic_names)


def _normalize_for_uri_userinfo_detection(value: str) -> str:
    """Return a detection-only copy with WHATWG special-scheme authority spelling."""

    def normalize_special_scheme(match: re.Match[str]) -> str:
        return f"{match.group('scheme')}://"

    normalized = _WHATWG_SPECIAL_SCHEME_START.sub(normalize_special_scheme, value)
    return _WHATWG_PROTOCOL_RELATIVE_START.sub("//", normalized)


def _reject_uri_userinfo(value: str) -> None:
    """Structurally inspect every RFC or browser-normalized URI embedded in *value*."""
    inspection_value = _normalize_for_uri_userinfo_detection(value)
    for match in _URI_REFERENCE_START.finditer(inspection_value):
        parsed = urlsplit(inspection_value[match.start() :])
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("source_reference must not contain URI userinfo")


def _reject_path_matrix_parameters(value: str) -> None:
    """Inspect path-only matrix names without treating bare fragment labels as parameters."""
    path_candidates = [re.split(r"[?#]", value, maxsplit=1)[0]]
    for match in _URI_REFERENCE_START.finditer(value):
        path_candidates.append(urlsplit(value[match.start() :]).path)
    for path in dict.fromkeys(path_candidates):
        for matrix_match in re.finditer(r";(?P<segment>[^;/]*)", path):
            parameter_name = matrix_match.group("segment").split("=", maxsplit=1)[0]
            if parameter_name and _is_secret_parameter_name(parameter_name):
                raise ValueError("source_reference must not contain a secret-bearing parameter")


def validate_inert_source_reference(value: str) -> None:
    """Reject authority-bearing source references after conservative normalization.

    The provider-neutral policy repeatedly percent-decodes the complete reference, rejects URI
    user information, and scans every query, assigned fragment, and URI path-matrix component.
    Parameter names are normalized across case, camel/acronym, digit, and separator boundaries
    before conservative authentication, credential, password, signature, secret, token, and
    key-compound semantics are rejected. Harmless public paths, query parameters, and bare fragment
    labels remain valid.
    """
    _require_text(value, field="source_reference")
    decoded = _decode_for_source_reference_policy(value)
    if any(unicode_category(character) == "Cc" for character in decoded):
        raise ValueError("source_reference must not contain control characters")
    _reject_uri_userinfo(decoded)

    # Split the complete decoded text so an earlier query or fragment is never discarded by a
    # later delimiter. Nested redirect-like parameters are intentionally inspected as well.
    components = re.finditer(r"(?P<delimiter>[?#])(?P<component>[^?#]*)", decoded)
    for component_match in components:
        delimiter = component_match.group("delimiter")
        for segment in re.split(r"[&;]", component_match.group("component")):
            if not segment:
                continue
            if delimiter == "#" and "=" not in segment:
                if ":" not in segment:
                    continue
                parameter_name = segment.split(":", maxsplit=1)[0]
            else:
                parameter_name = segment.split("=", maxsplit=1)[0]
            if parameter_name and _is_secret_parameter_name(parameter_name):
                raise ValueError("source_reference must not contain a secret-bearing parameter")

    _reject_path_matrix_parameters(decoded)

    lowered = decoded.casefold()
    if any(marker in lowered for marker in ("authorization:", "bearer ", "basic ")):
        raise ValueError("source_reference must not contain authorization material")


@dataclass(frozen=True, slots=True)
class ProvenanceRef:
    """Lightweight provenance reference retained alongside Milestone 2 raw-lineage contracts."""

    provenance_id: ProvenanceId
    source: str
    source_reference: str

    def __post_init__(self) -> None:
        if not isinstance(self.provenance_id, ProvenanceId):
            raise TypeError("provenance_id must be a ProvenanceId")
        _require_text(self.source, field="source")
        validate_inert_source_reference(self.source_reference)


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """Typed reference from a decision record to its provenance."""

    evidence_id: EvidenceId
    provenance: ProvenanceRef

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_id, EvidenceId):
            raise TypeError("evidence_id must be an EvidenceId")
        if not isinstance(self.provenance, ProvenanceRef):
            raise TypeError("provenance must be a ProvenanceRef")
