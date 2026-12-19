"""Enforce dependency direction for the framework-independent core."""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Iterator
from pathlib import Path

PACKAGE_ROOT = Path(__file__).parents[2] / "src" / "ai_trading_lab"
REPOSITORY_ROOT = PACKAGE_ROOT.parents[1]
DOMAIN_ROOT = PACKAGE_ROOT / "domain"
PORTS_ROOT = PACKAGE_ROOT / "application" / "ports"
LEAN_ROOT = REPOSITORY_ROOT / "validation" / "lean"
VECTORBT_ADAPTER = PACKAGE_ROOT / "adapters" / "research_engines" / "vectorbt.py"


def _python_files(root: Path) -> tuple[Path, ...]:
    """Return the Python modules below an architectural layer."""
    return tuple(sorted(root.rglob("*.py")))


def _module_name(path: Path) -> str:
    """Return the importable module name for a package path."""
    relative_parts = path.relative_to(PACKAGE_ROOT.parent).with_suffix("").parts
    if relative_parts[-1] == "__init__":
        relative_parts = relative_parts[:-1]
    return ".".join(relative_parts)


def _resolve_relative_import(path: Path, node: ast.ImportFrom) -> tuple[str, ...]:
    """Resolve a relative import so layer checks can inspect its destination."""
    current_parts = _module_name(path).split(".")
    if path.name != "__init__.py":
        current_parts = current_parts[:-1]

    parent_count = node.level - 1
    base_parts = current_parts[: len(current_parts) - parent_count]
    if node.module is not None:
        return (".".join((*base_parts, *node.module.split("."))),)
    return tuple(".".join((*base_parts, alias.name)) for alias in node.names)


def _imported_modules(path: Path) -> Iterator[str]:
    """Yield every module imported by *path*."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                yield from _resolve_relative_import(path, node)
            elif node.module is not None:
                yield node.module


def _is_standard_library(module: str) -> bool:
    """Return whether *module* is supplied by the Python standard library."""
    return module.split(".", maxsplit=1)[0] in sys.stdlib_module_names


def _is_domain_module(module: str) -> bool:
    """Return whether *module* is the domain package or one of its children."""
    return module == "ai_trading_lab.domain" or module.startswith("ai_trading_lab.domain.")


def test_domain_depends_only_on_domain_and_standard_library() -> None:
    """The permanent domain core must not depend on an outward layer or package."""
    domain_files = _python_files(DOMAIN_ROOT)
    assert domain_files, "The Milestone 1B domain package must contain Python modules"

    violations: list[str] = []
    for path in domain_files:
        for imported_module in _imported_modules(path):
            if _is_standard_library(imported_module) or _is_domain_module(imported_module):
                continue
            violations.append(f"{path.relative_to(PACKAGE_ROOT.parent)} -> {imported_module}")

    assert violations == [], "Domain dependency violations:\n" + "\n".join(violations)


def test_application_ports_depend_only_on_domain_and_standard_library() -> None:
    """Application-owned ports may name domain objects but no outward concerns."""
    port_files = _python_files(PORTS_ROOT)
    assert port_files, "The Milestone 1B application ports package must contain Python modules"

    violations: list[str] = []
    for path in port_files:
        for imported_module in _imported_modules(path):
            if _is_standard_library(imported_module) or _is_domain_module(imported_module):
                continue
            violations.append(f"{path.relative_to(PACKAGE_ROOT.parent)} -> {imported_module}")

    assert violations == [], "Application-port dependency violations:\n" + "\n".join(violations)


def test_lean_dependency_is_confined_to_the_outward_adapter_and_validation_project() -> None:
    """The permanent Python core must never import or bundle QuantConnect LEAN."""
    violations: list[str] = []
    for path in _python_files(PACKAGE_ROOT):
        for imported_module in _imported_modules(path):
            if imported_module.lower().startswith(("quantconnect", "pythonnet")):
                violations.append(f"{path.relative_to(PACKAGE_ROOT.parent)} -> {imported_module}")
    assert violations == []

    project = (LEAN_ROOT / "LeanValidation.csproj").read_text(encoding="utf-8")
    assert 'PackageReference Include="QuantConnect.Lean" Version="[2.5.17924]"' in project
    assert not any(
        value in project.lower() for value in ("docker", "lean-cli", "brokerage.interactivebrokers")
    )
    assert (
        'PackageReference Include="QuantConnect.pythonnet" Version="[2.0.64]" '
        'IncludeAssets="compile" PrivateAssets="all"'
    ) in project
    assert "RejectPythonRuntime" in project

    sdk_pin = json.loads((REPOSITORY_ROOT / "global.json").read_text(encoding="utf-8"))
    assert sdk_pin == {
        "sdk": {
            "version": "10.0.302",
            "rollForward": "disable",
            "allowPrerelease": False,
        }
    }
    assert not (LEAN_ROOT / "global.json").exists()


def test_lean_validation_has_no_provider_broker_account_or_live_surface() -> None:
    source = (LEAN_ROOT / "Program.cs").read_text(encoding="utf-8")
    program = source.lower()
    for prohibited in (
        "ibrokerage",
        "idatafeed",
        "idataqueue",
        "api token",
        "account id",
        "live mode",
        "submitorderrequest",
        "quantconnect.api",
        "python.runtime",
        "pythonengine",
    ):
        assert prohibited not in program
    assert "ValidatePrecisionRankingInvariant();" in source
    assert ".OrderByDescending(item => item.Momentum)" in source
    assert ".OrderByDescending(item => ParseDecimal(item.Momentum))" not in source

    adapter = (PACKAGE_ROOT / "adapters/research_engines/lean.py").read_text(encoding="utf-8")
    interface = (PACKAGE_ROOT / "interfaces/lean_validation.py").read_text(encoding="utf-8")
    assert (
        '_PINNED_PROJECT = (_REPOSITORY_ROOT / "validation/lean/LeanValidation.csproj")' in adapter
    )
    assert "_reject_python_runtime(self._project)" in adapter
    assert 'parser.add_argument("--dotnet"' not in interface
    assert 'parser.add_argument("--project"' not in interface


def test_vectorbt_dependency_is_confined_to_the_trusted_outward_adapter() -> None:
    imports: list[Path] = []
    for path in _python_files(PACKAGE_ROOT):
        if any(
            module == "vectorbt" or module.startswith("vectorbt.")
            for module in _imported_modules(path)
        ):
            imports.append(path)
    assert imports == [VECTORBT_ADAPTER]

    pyproject = (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'research-vectorbt = [\n    "vectorbt==1.1.0",\n]' in pyproject
    assert "vectorbt[full]" not in pyproject
    assert "vectorbt[rust]" not in pyproject

    source_text = VECTORBT_ADAPTER.read_text(encoding="utf-8")
    tree = ast.parse(source_text, filename=str(VECTORBT_ADAPTER))
    vectorbt_imports = [
        node
        for node in ast.walk(tree)
        if (isinstance(node, ast.Import) and any(alias.name == "vectorbt" for alias in node.names))
        or (isinstance(node, ast.ImportFrom) and node.module == "vectorbt")
    ]
    assert len(vectorbt_imports) == 1
    assert isinstance(vectorbt_imports[0], ast.Import)
    assert [(alias.name, alias.asname) for alias in vectorbt_imports[0].names] == [
        ("vectorbt", "vbt")
    ]

    direct_imports = tuple(_imported_modules(VECTORBT_ADAPTER))
    for prohibited_root in (
        "alpaca",
        "binance",
        "ccxt",
        "http",
        "multiprocessing",
        "os",
        "playwright",
        "requests",
        "schedule",
        "selenium",
        "socket",
        "subprocess",
        "telegram",
        "urllib",
        "webbrowser",
        "yfinance",
    ):
        assert not any(
            module == prohibited_root or module.startswith(f"{prohibited_root}.")
            for module in direct_imports
        )

    # This checks application-owned invocation, not vectorbt's accepted eager transitive imports.
    source = source_text.lower()
    for prohibited in (
        "yfdata",
        "binancedata",
        "alpacadata",
        "ccxtdata",
        "telegram",
        "messaging",
        "schedule.",
        "schedulemanager",
        "requests.",
        "urlopen",
        "webbrowser.",
        "socket.",
        "os.getenv",
        "os.environ",
        "download(",
        "credential_lookup",
        "account_client",
        "broker",
        "place_order",
        "submit_order",
        "live_execution",
        "release_holdout",
        "recommend_strategy",
        "promote_strategy",
    ):
        assert prohibited not in source


def test_local_shadow_surface_has_no_network_provider_or_trading_path() -> None:
    """REQ-SHADOW-001 stays local, synthetic, and trading-disabled."""
    shadow_files = (
        PACKAGE_ROOT / "application" / "local_shadow.py",
        PACKAGE_ROOT / "adapters" / "storage" / "jsonl_research.py",
        PACKAGE_ROOT / "interfaces" / "local_shadow.py",
    )
    prohibited_roots = (
        "aiohttp",
        "alpaca",
        "databento",
        "http",
        "httpx",
        "playwright",
        "requests",
        "socket",
        "telegram",
        "urllib",
        "webbrowser",
        "ai_trading_lab.adapters.massive",
        "ai_trading_lab.adapters.massive_empirical",
        "ai_trading_lab.adapters.massive_membership",
        "ai_trading_lab.interfaces.massive_validation",
    )
    for path in shadow_files:
        imports = tuple(_imported_modules(path))
        source = path.read_text(encoding="utf-8").lower()
        for prohibited_root in prohibited_roots:
            assert not any(
                module == prohibited_root or module.startswith(f"{prohibited_root}.")
                for module in imports
            )
        for prohibited in (
            "urlopen",
            "place_order",
            "submit_order",
            "live_execution",
            "trading_enabled=true",
            'add_argument("--trading',
        ):
            assert prohibited not in source
        assert "trading_enabled" in source
        assert "false" in source
