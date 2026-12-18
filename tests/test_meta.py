"""Meta-tests enforcing pare family invariants on src/pare_sql."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "pare_sql"


def test_zero_non_stdlib_imports_in_src() -> None:
    """Enforce zero third-party imports in core src/pare_sql."""
    allowed = set(sys.stdlib_module_names) | {"pare_sql"}
    offenders: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top not in allowed:
                        offenders.append(f"{py_file.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".", 1)[0]
                if top not in allowed:
                    offenders.append(f"{py_file.name}: from {node.module}")

    assert offenders == [], f"Non-stdlib imports found in src/pare_sql: {offenders}"


def test_zero_coverage_pragmas_in_src() -> None:
    """Forbid # pragma: no cover bypasses in src/pare_sql."""
    offenders: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        if "pragma: no cover" in text:
            offenders.append(str(py_file))

    assert offenders == [], f"Coverage pragmas found in src/pare_sql: {offenders}"
