"""Smoke tests for the package scaffold."""

import ai_trading_lab


def test_package_import() -> None:
    """The source-layout package is importable in the locked environment."""
    assert ai_trading_lab.__name__ == "ai_trading_lab"
