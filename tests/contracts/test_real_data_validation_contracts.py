"""Repository contracts for the deferred Milestone 7 Slice 2 validation path."""

from __future__ import annotations

import ast
from pathlib import Path

from ai_trading_lab.domain import real_data_validation as facade
from ai_trading_lab.domain import real_data_validation_evidence as evidence_contracts


def test_deferred_real_data_boundary_is_provider_neutral_and_code_only() -> None:
    repository = Path(__file__).resolve().parents[2]
    paths = (
        repository / "src/ai_trading_lab/domain/real_data_validation.py",
        repository / "src/ai_trading_lab/domain/real_data_validation_evidence.py",
        repository / "src/ai_trading_lab/application/real_data_validation.py",
        repository / "src/ai_trading_lab/application/deferred_real_data_validation.py",
        repository / "src/ai_trading_lab/application/ports/empirical_diagnostics.py",
        repository / "src/ai_trading_lab/application/ports/real_data_validation.py",
    )
    prohibited_import_roots = {
        "http",
        "os",
        "requests",
        "socket",
        "subprocess",
        "urllib",
    }
    for path in paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        imports = {
            node.names[0].name.split(".", maxsplit=1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
        } | {
            node.module.split(".", maxsplit=1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        }
        assert prohibited_import_roots.isdisjoint(imports), path
        assert "MASSIVE_API_KEY" not in source
        assert "api.massive.com" not in source


def test_requirement_and_architecture_lock_all_authoritative_semantics() -> None:
    repository = Path(__file__).resolve().parents[2]
    ledger = (repository / "docs/requirements/ledger.toml").read_text(encoding="utf-8")
    architecture = (repository / "docs/architecture/m7_real_data_validation.md").read_text(
        encoding="utf-8"
    )
    contracts = (repository / "docs/data-contracts/core-models.md").read_text(encoding="utf-8")
    combined = " ".join((ledger, architecture, contracts))

    for phrase in (
        "USD 100,000",
        "0.19",
        "0.95",
        "0.05",
        "0.0015",
        "ending_equity / starting_equity - 1",
        "(1 + strategy_net_return) / (1 + spy_net_return) - 1",
        "entry-and-exit executed notional",
        "zero to positive",
        "sum exactly to the requested",
        "every completed XNYS session close",
        "splits precede",
        "ticker changes create no economic return",
        "at least 30",
        "sessions 405-499",
        "two byte-identical",
        "at least 20",
        "same fresh private generation",
        "primitive",
        "application-owned",
        "precision 28",
        "ROUND_HALF_EVEN",
    ):
        assert phrase in combined


def test_private_ports_expose_no_resume_retune_refetch_or_release_reset() -> None:
    repository = Path(__file__).resolve().parents[2]
    path = repository / "src/ai_trading_lab/application/ports/real_data_validation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    methods = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    assert methods == {
        "abort_failed_generation",
        "acquire_selected_data",
        "acquire_selection_inputs",
        "bind_raw_holdout",
        "claim_release",
        "claim_terminal_attempt",
        "claim_holdout_once",
        "execute",
        "register_pre_holdout",
        "reserve_acquisition",
        "tombstone_acquisition",
    }
    assert not methods & {
        "adopt",
        "refetch",
        "release_again",
        "replace_configuration",
        "reset",
        "resume",
        "retune",
    }


def test_empirical_diagnostic_is_separate_closed_and_authority_inert() -> None:
    repository = Path(__file__).resolve().parents[2]
    empirical_path = repository / "src/ai_trading_lab/application/ports/empirical_diagnostics.py"
    probe_path = repository / "src/ai_trading_lab/application/ports/real_data_probe.py"
    empirical = empirical_path.read_text(encoding="utf-8")
    probe = probe_path.read_text(encoding="utf-8")

    assert "class EmpiricalFailureClass" in empirical
    assert "class EmpiricalFailurePhase" in empirical
    assert "class EmpiricalFailureOperation" in empirical
    assert "class EmpiricalFailureDiagnostic" in empirical
    assert "class ProbeFailureDiagnostic" in probe
    assert "EmpiricalFailure" not in probe
    for operation in (
        "control",
        "session0-membership",
        "session0-benchmark",
        "grouped-liquidity",
        "selection-finalization",
        "selected-calendar",
        "selected-ticker-events",
        "selected-splits",
        "selected-dividends",
        "selected-minutes",
        "selected-finalization",
    ):
        assert f'"{operation}"' in empirical
    for prohibited in (
        "retry(",
        "resume(",
        "adopt(",
        "release_holdout",
        "recommend",
        "trade(",
    ):
        assert prohibited not in empirical


def test_generic_tombstone_is_the_only_durable_failure_api() -> None:
    repository = Path(__file__).resolve().parents[2]
    path = repository / "src/ai_trading_lab/application/ports/real_data_validation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    methods = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    tombstone = methods["tombstone_acquisition"]
    assert [argument.arg for argument in tombstone.args.args] == [
        "self",
        "acquisition_scope_identity",
    ]
    assert [argument.arg for argument in tombstone.args.kwonlyargs] == ["failure_digest"]
    assert "diagnostic" not in ast.unparse(tombstone)
    assert "publish_acquisition_diagnostic" not in methods


def test_acquisition_and_durable_closure_code_cannot_reference_empirical_diagnostics() -> None:
    repository = Path(__file__).resolve().parents[2]
    guarded = (
        repository / "src/ai_trading_lab/adapters/massive.py",
        repository / "src/ai_trading_lab/adapters/massive_empirical.py",
        repository / "src/ai_trading_lab/application/ports/real_data_validation.py",
    )
    prohibited = {
        "EmpiricalFailureDiagnostic",
        "canonical_empirical_diagnostic",
        "publish_acquisition_diagnostic",
        "_persist_empirical_failure_diagnostic",
    }
    for path in guarded:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        references = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }
        imports = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        }
        assert not references.intersection(prohibited), path
        assert "ai_trading_lab.application.ports.empirical_diagnostics" not in imports, path


def test_preclosure_acquisition_has_no_diagnostic_materialization_or_transferable_authority() -> (
    None
):
    repository = Path(__file__).resolve().parents[2]
    massive_path = repository / "src/ai_trading_lab/adapters/massive.py"
    massive_tree = ast.parse(massive_path.read_text(encoding="utf-8"), filename=str(massive_path))
    acquire = next(
        node
        for node in ast.walk(massive_tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_acquire_empirical_bounded"
    )
    acquire_source = ast.unparse(acquire)
    prohibited_acquisition_material = {
        "EmpiricalFailureDiagnostic",
        "failure_class",
        "failure_hint",
        "empirical_hint",
        "diagnostic",
    }
    assert not any(value in acquire_source for value in prohibited_acquisition_material)

    obsolete_paths = (
        repository / "src/ai_trading_lab/application/empirical_failure_vault.py",
        repository / "src/ai_trading_lab/application/empirical_failure_observer.py",
        repository / "src/ai_trading_lab/adapters/massive_empirical_failure_observer.py",
    )
    assert not any(path.exists() for path in obsolete_paths)
    production = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (repository / "src/ai_trading_lab").rglob("*.py")
    )
    for prohibited in (
        "_DurableFailureClosure",
        "_ClosureReceipt",
        "PendingFailureVault",
        "_PendingFailure",
        "OpaqueEmpiricalFailure",
        "_empirical_failure_closure",
        "PRE_TOMBSTONE_DIAGNOSTIC_MATERIALIZATION",
    ):
        assert prohibited not in production


def test_single_coordinator_structurally_owns_closed_and_mandatory_invocations() -> None:
    repository = Path(__file__).resolve().parents[2]

    def method_source(relative: str, name: str) -> str:
        path = repository / relative
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        method = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == name
        )
        segment = ast.get_source_segment(source, method)
        assert segment is not None
        return segment

    coordinator_path = repository / "src/ai_trading_lab/application/empirical_failure_closure.py"
    coordinator_source = coordinator_path.read_text(encoding="utf-8")
    coordinator_tree = ast.parse(coordinator_source, filename=str(coordinator_path))
    owner = next(
        node
        for node in coordinator_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "_EmpiricalFailureClosureCoordinator"
    )
    close = next(
        node
        for node in owner.body
        if isinstance(node, ast.FunctionDef) and node.name == "_close_failure"
    )
    closure = ast.get_source_segment(coordinator_source, close)
    assert closure is not None
    assert closure.index("self._application_failed = True") < closure.index("tombstone_acquisition")
    assert closure.index("tombstone_acquisition") < closure.index("abort_failed_generation")
    assert closure.index("abort_failed_generation") < closure.index("self._state = self._CLOSED")
    assert closure.index("self._state = self._CLOSED") < closure.index("self._classifier")

    production_paths = tuple((repository / "src/ai_trading_lab").rglob("*.py"))
    closed_declarations: list[tuple[Path, str]] = []
    invocations: dict[str, list[Path]] = {
        "tombstone_acquisition": [],
        "abort_failed_generation": [],
        "_classifier": [],
    }
    for path in production_paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                rendered = ast.unparse(node)
                if "_CLOSED" in rendered or "_state = 'CLOSED'" in rendered:
                    closed_declarations.append((path, rendered))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in invocations:
                    invocations[node.func.attr].append(path)
    assert closed_declarations
    assert {path for path, _ in closed_declarations} == {coordinator_path}
    assert invocations == {
        "tombstone_acquisition": [coordinator_path],
        "abort_failed_generation": [coordinator_path],
        "_classifier": [coordinator_path],
    }

    durable = method_source(
        "src/ai_trading_lab/adapters/massive_empirical.py", "tombstone_acquisition"
    )
    assert durable.index("self._scope_failed = True") < durable.index(
        "self._client._tombstone_empirical_scope"
    )
    assert "return" not in durable

    tombstone = method_source(
        "src/ai_trading_lab/adapters/massive.py", "_tombstone_empirical_scope"
    )
    created = tombstone.index("self._create_empirical_claim_directory")
    scope_revalidated = tombstone.rindex("current_scope =")
    tombstone_revalidated = tombstone.rindex("failure =")
    assert created < scope_revalidated < tombstone_revalidated


def test_massive_classifier_is_a_stateless_postclosed_leaf() -> None:
    repository = Path(__file__).resolve().parents[2]
    path = repository / "src/ai_trading_lab/adapters/massive_empirical_failure_classifier.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))

    assert not any(isinstance(node, ast.ClassDef) for node in tree.body)
    assert not any(isinstance(node, (ast.Assign, ast.AnnAssign)) for node in tree.body)
    classifier = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_classify_massive_empirical_failure"
    )
    assert [argument.arg for argument in classifier.args.args] == ["error", "operation"]
    for prohibited in (
        "_CLOSED",
        "scope",
        "tombstone",
        "receipt",
        "vault",
        "token",
        "abort_failed_generation",
        "tombstone_acquisition",
    ):
        assert prohibited not in source


def test_terminal_contract_has_no_recommendation_or_trading_operation() -> None:
    repository = Path(__file__).resolve().parents[2]
    domain = (repository / "src/ai_trading_lab/domain/real_data_validation.py").read_text(
        encoding="utf-8"
    )
    evidence = (
        repository / "src/ai_trading_lab/domain/real_data_validation_evidence.py"
    ).read_text(encoding="utf-8")
    application = (repository / "src/ai_trading_lab/application/real_data_validation.py").read_text(
        encoding="utf-8"
    )

    assert "trading_enabled: bool = False" in evidence
    for prohibited in (
        "submit_order",
        "place_order",
        "publish_recommendation",
        "promote_strategy",
        "connect_broker",
    ):
        assert prohibited not in domain
        assert prohibited not in evidence
        assert prohibited not in application


def test_authoritative_outputs_and_reconciliation_are_not_publicly_constructible() -> None:
    repository = Path(__file__).resolve().parents[2]
    path = repository / "src/ai_trading_lab/domain/real_data_validation_evidence.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    decorators = {
        node.name: ast.unparse(node.decorator_list[0])
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.decorator_list
    }

    assert "init=False" in decorators["PerformanceEvidence"]
    assert "init=False" in decorators["FoldPerformance"]
    assert "init=False" in decorators["RealDataReconciliation"]


def test_bulk_and_holdout_boundaries_expose_two_phase_and_identity_authority() -> None:
    repository = Path(__file__).resolve().parents[2]
    domain = (repository / "src/ai_trading_lab/domain/real_data_validation_evidence.py").read_text(
        encoding="utf-8"
    )
    application = (
        repository / "src/ai_trading_lab/application/deferred_real_data_validation.py"
    ).read_text(encoding="utf-8")

    assert "selection_artifact_labels" in domain
    assert "selected_artifact_labels" in domain
    assert "holdout_artifact_labels" in domain
    assert "_ISSUANCE" in application
    assert "claim_release" in application
    assert 'lifecycle.stage = "claimed"' in application
    assert 'lifecycle.stage = "terminal-consumed"' in application
    assert "self_reconciled" not in domain


def test_eligibility_apis_exclude_caller_configuration_and_terminal_primitives() -> None:
    repository = Path(__file__).resolve().parents[2]
    path = repository / "src/ai_trading_lab/application/deferred_real_data_validation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    methods = {
        node.name: tuple(argument.arg for argument in node.args.args + node.args.kwonlyargs)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }

    assert methods["prepare_pre_holdout_selection"] == ("self", "bundle")
    assert methods["validate_released_holdout"] == ("self", "selection", "release")
    assert not {
        "configurations",
        "core_strategy",
        "core_benchmark",
        "strategy_primitives",
        "spy_primitives",
    } & set(methods["prepare_pre_holdout_selection"] + methods["validate_released_holdout"])


def test_single_facade_reexports_exact_v3_authority_and_cost_constants() -> None:
    assert facade.REAL_DATA_CASE_SCHEMA == evidence_contracts.REAL_DATA_CASE_SCHEMA
    assert facade.REAL_DATA_EVIDENCE_SCHEMA == evidence_contracts.REAL_DATA_EVIDENCE_SCHEMA
    assert facade.CORE_COST_PER_FILLED_SIDE is evidence_contracts.CORE_COST_PER_FILLED_SIDE
    assert facade.STARTING_EQUITY is evidence_contracts.STARTING_EQUITY
    repository = Path(__file__).resolve().parents[2]
    for relative in (
        "src/ai_trading_lab/domain/real_data_validation.py",
        "src/ai_trading_lab/application/real_data_validation.py",
    ):
        assert "_Legacy" not in (repository / relative).read_text(encoding="utf-8")
