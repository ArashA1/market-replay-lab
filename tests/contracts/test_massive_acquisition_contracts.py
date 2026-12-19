from __future__ import annotations

import ast
import subprocess
from pathlib import Path


def test_massive_boundary_is_standard_library_get_only_and_secret_free_in_git() -> None:
    repository = Path(__file__).resolve().parents[2]
    adapter = (repository / "src/ai_trading_lab/adapters/massive.py").read_text()
    port = (
        repository / "src/ai_trading_lab/application/ports/market_data_acquisition.py"
    ).read_text()

    assert 'method="GET"' in adapter
    assert "api.massive.com" in adapter
    assert "Authorization" in adapter
    assert "import requests" not in adapter
    assert "from requests" not in adapter
    assert "import httpx" not in adapter
    assert "from httpx" not in adapter
    assert "import polygon" not in adapter.lower()
    assert "from polygon" not in adapter.lower()
    assert "apiKey" not in adapter
    assert "credentials and secrets are prohibited from request queries" in port

    tracked = subprocess.run(
        ("git", "ls-files", "-z"),
        cwd=repository,
        check=True,
        capture_output=True,
    ).stdout.split(b"\0")
    assert all(b"Private/ai-trading-lab-data" not in path for path in tracked)
    assert all(b"m7-massive/raw" not in path for path in tracked)


def test_provider_identity_terminology_is_confined_to_the_massive_adapter() -> None:
    repository = Path(__file__).resolve().parents[2]
    provider_neutral_paths = (
        *(repository / "src/ai_trading_lab/application").rglob("*.py"),
        *(repository / "src/ai_trading_lab/domain").rglob("*.py"),
        *(repository / "src/ai_trading_lab/interfaces").rglob("*.py"),
        repository / "docs/architecture/m7_real_data_validation.md",
        repository / "docs/architecture/system-boundaries.md",
        repository / "docs/data-contracts/core-models.md",
        repository / "docs/evidence/milestone-7-real-data-probe.md",
    )
    for path in provider_neutral_paths:
        assert "figi" not in path.read_text(encoding="utf-8").lower(), path

    adapter_path = repository / "src/ai_trading_lab/adapters/massive.py"
    adapter_tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    provider_literals = [
        node.value
        for node in ast.walk(adapter_tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "figi" in node.value.lower()
    ]
    assert provider_literals == ["composite_figi"]


def test_probe_port_exposes_only_typed_authority_writers_and_one_bundle_lock() -> None:
    repository = Path(__file__).resolve().parents[2]
    port_path = repository / "src/ai_trading_lab/application/ports/real_data_probe.py"
    port_tree = ast.parse(port_path.read_text(encoding="utf-8"))
    protocol = next(
        node
        for node in port_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "PrivateAvailabilityProbePort"
    )
    methods = {
        node.name
        for node in protocol.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    assert "exclusive_bundle" in methods
    assert "generation_id" in methods
    assert {"persist_probe_horizon", "persist_probe_report", "abort_generation"} <= methods
    assert "load_probe_horizon" not in methods
    assert "write_private_json" not in methods
    assert "read_private_json" not in methods

    adapter = (repository / "src/ai_trading_lab/adapters/massive.py").read_text(encoding="utf-8")
    for reserved in (
        'filesystem_path.startswith("raw/")',
        'filesystem_path.startswith("manifests/")',
        'filesystem_path.startswith("state/")',
        '"final-summary.json"',
        '"probe/provider-checkpoint.json"',
    ):
        assert reserved in adapter
    canonicalization = "relative_path = self._canonical_private_relative_path(relative_path)"
    classification = "if self._reserved_private_path(relative_path):"
    assert canonicalization in adapter
    assert adapter.index(canonicalization) < adapter.index(classification)
    assert "posixpath.normpath(relative_path)" in adapter
    assert 'unicodedata.normalize("NFKC", relative_path).casefold()' in adapter


def test_m7_generation_contract_forbids_all_cross_process_adoption() -> None:
    repository = Path(__file__).resolve().parents[2]
    architecture = (repository / "docs/architecture/m7_real_data_validation.md").read_text(
        encoding="utf-8"
    )
    normalized = " ".join(architecture.split())

    assert "never enumerates, parses, adopts, migrates, repairs, resumes, or deletes" in normalized
    assert "failed generations publish no final summary" in normalized
    assert "Only a fully successful current-process probe" in normalized
    interface = (repository / "src/ai_trading_lab/interfaces/massive_validation.py").read_text(
        encoding="utf-8"
    )
    assert "resumable" not in interface


def test_inactive_continuity_is_fixed_bounded_stable_identity_evidence() -> None:
    repository = Path(__file__).resolve().parents[2]
    adapter = (repository / "src/ai_trading_lab/adapters/massive.py").read_text(encoding="utf-8")
    membership = (repository / "src/ai_trading_lab/adapters/massive_membership.py").read_text(
        encoding="utf-8"
    )
    architecture = (repository / "docs/architecture/m7_real_data_validation.md").read_text(
        encoding="utf-8"
    )
    normalized = " ".join(architecture.split())

    assert "_INACTIVE_IDENTITY_CANDIDATE_LIMIT = 5" in adapter
    assert "inactive_identity != session0_identity" in adapter
    assert 're.compile(r"BBG[0-9B-DF-HJ-NP-TV-Z]{8}[0-9]\\Z")' in membership
    assert "_valid_composite_figi" in adapter
    assert "inactive_identity == ticker" in adapter
    assert "security_identity == ticker" in adapter
    assert "bounded inactive/session-0 candidates contain no matching" in adapter
    assert "exactly five deterministic candidates" in normalized
    assert "Same ticker text" in normalized
    assert "Ticker-event capability uses a separate deterministic witness" in normalized
    assert "Historically reusable ticker text never addresses this request" in normalized
    assert (
        "expected_events = self._ticker_events_request(validated_ticker_event_witness)" in adapter
    )
    assert "_CHECKPOINT_SCHEMA_VERSION = 12" in adapter


def test_pending_failure_diagnostic_is_typed_durable_bounded_and_authority_inert() -> None:
    repository = Path(__file__).resolve().parents[2]
    adapter = (repository / "src/ai_trading_lab/adapters/massive.py").read_text(encoding="utf-8")
    port = (repository / "src/ai_trading_lab/application/ports/real_data_probe.py").read_text(
        encoding="utf-8"
    )
    application = (repository / "src/ai_trading_lab/application/real_data_validation.py").read_text(
        encoding="utf-8"
    )
    interface = (repository / "src/ai_trading_lab/interfaces/massive_validation.py").read_text(
        encoding="utf-8"
    )
    classification = adapter[
        adapter.index("def _pending_failure_diagnostic") : adapter.index(
            "def _recover_frozen_payload", adapter.index("def _pending_failure_diagnostic")
        )
    ]

    for failure_class in (
        "credential-response-rejection",
        "deadline-cap-or-policy",
        "local-accounting-persistence",
        "local-artifact-persistence-or-integrity",
        "provider-http-status-rejection",
        "response-contract-validation",
        "retryable-provider-http-status-exhausted",
        "transport-failure",
        "unexpected-internal-failure",
    ):
        assert failure_class in port
    assert "def _failed_probe_transaction_error" in classification
    assert "self._persist_generation_tombstone(_FAILED_PROBE_TRANSACTION_REASON)" in classification
    assert "self._persist_probe_failure_diagnostic(diagnostic)" in classification
    assert "_PROBE_FAILURE_DIAGNOSTIC_PATH" in adapter
    assert "class ProbeFailureDiagnostic" in port
    assert "class ProbeFailureClass" in port
    assert "raise failed_transaction from None" in adapter
    assert "raise MassiveResponseDriftError(blocker) from error" not in adapter
    assert "if self._pending_probe_transaction_active():" in adapter
    assert "message = _FAILED_PROBE_TRANSACTION_REASON" in adapter
    assert "http_status={diagnostic.http_status}" in classification
    assert "str(error)" not in classification
    assert "error.args" not in classification
    assert "type(error).__name__" not in classification
    assert '"probe_failure_class"' in application
    assert '"probe_failure_class"' in interface
    assert (
        "failure_diagnostic"
        not in adapter[
            adapter.index(
                "expected_fields = {", adapter.index("def persist_probe_report")
            ) : adapter.index(
                "if (",
                adapter.index("expected_fields = {", adapter.index("def persist_probe_report")),
            )
        ]
    )
    assert (
        "_persist_probe_failure_diagnostic"
        not in adapter[
            adapter.index("def _reserve_empirical_acquisition_scope") : adapter.index(
                "def persist_probe_horizon"
            )
        ]
    )
    assert "_CHECKPOINT_SCHEMA_VERSION = 12" in adapter
    assert "class ProbeFailurePhase" in port
    for phase in (
        "candidate-validation",
        "precommit-cas",
        "guarded-begin",
        "checkpoint-publication",
        "receipt-publication",
        "clean-control-publication",
        "postcommit-verification",
    ):
        assert phase in port


def test_probe_and_empirical_selection_share_the_repaired_membership_contract() -> None:
    repository = Path(__file__).resolve().parents[2]
    probe = (repository / "src/ai_trading_lab/adapters/massive.py").read_text(encoding="utf-8")
    empirical = (repository / "src/ai_trading_lab/adapters/massive_empirical.py").read_text(
        encoding="utf-8"
    )
    membership = (repository / "src/ai_trading_lab/adapters/massive_membership.py").read_text(
        encoding="utf-8"
    )
    probe_port = (repository / "src/ai_trading_lab/application/ports/real_data_probe.py").read_text(
        encoding="utf-8"
    )
    evidence = (
        repository / "src/ai_trading_lab/domain/real_data_validation_evidence.py"
    ).read_text(encoding="utf-8")

    for consumer in (probe, empirical):
        assert "dated_xnys_common_stock_membership_request" in consumer
        assert "dated_spy_benchmark_request" in consumer
        assert "validate_common_stock_membership" in consumer
        assert "validate_spy_benchmark" in consumer
        assert "project_massive_membership_and_benchmark" in consumer
    assert "MINIMUM_IDENTITY_ELIGIBLE_COMMON_STOCKS = 50" in membership
    assert "MAXIMUM_MEMBERSHIP_PAGES = 5" in membership
    assert "SESSION0_SPY_BENCHMARK_IDENTITY" in probe_port
    assert 'PRIVATE_SELECTION_SCHEMA = "m7-private-selection-source-v3"' in evidence
    assert 'PRIVATE_BUNDLE_SCHEMA = "m7-private-bundle-source-v3"' in evidence
    assert 'PRIVATE_HOLDOUT_SCHEMA = "m7-private-holdout-source-v3"' in evidence
    assert 'REAL_DATA_CASE_SCHEMA = "m7-real-data-lean-case-v4"' in evidence
    assert 'REAL_DATA_EVIDENCE_SCHEMA = "m7-real-data-lean-evidence-v4"' in evidence
    assert "provider_type" not in evidence
    assert "NEUTRAL_MEMBERSHIP_IDENTITY_POLICY_VERSION" in evidence
    assert "validate_neutral_stable_instrument_id" in evidence


def test_minute_probe_preserves_sparse_and_extended_hours_provider_semantics() -> None:
    repository = Path(__file__).resolve().parents[2]
    adapter = (repository / "src/ai_trading_lab/adapters/massive.py").read_text(encoding="utf-8")
    architecture = (repository / "docs/architecture/m7_real_data_validation.md").read_text(
        encoding="utf-8"
    )
    normalized = " ".join(architecture.split())

    assert "_validate_sparse_session_minutes" in adapter
    assert "dense_sample_with_extended = sample_minutes + statistics.extended_hours_bars" in adapter
    assert "worst_projected_bars" in adapter
    assert "minute payload unexpectedly requires pagination" in adapter
    assert "minute aggregates do not exactly match" not in adapter
    assert "qualifying trades" in normalized
    assert "never fabricated or forward-filled" in normalized
    assert "dense 1,770-minute regular-session floor" in normalized
