"""Conformance tests matching pare-spec/conformance/cases/*.json."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pare_sql import cli


def test_conformance_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify pare-spec exit-codes conformance cases."""
    # Clean repo -> 0
    (tmp_path / "ok.sql").write_text("CREATE VIEW v1 AS SELECT 1 FROM base;\n", encoding="utf-8")
    assert cli.main(["check", str(tmp_path)]) == 0
    capsys.readouterr()

    # Strong warning without --fail-on-warn -> 0; with --fail-on-warn -> 1
    (tmp_path / "warn.sql").write_text(
        "-- pare: ignore-next-line dag/import-cycle\n"
        "CREATE VIEW v_loop AS SELECT * FROM v_loop;\n",
        encoding="utf-8",
    )
    assert cli.main(["check", str(tmp_path)]) == 0
    capsys.readouterr()
    assert cli.main(["check", "--fail-on-warn", str(tmp_path)]) == 1
    capsys.readouterr()

    # Policy error -> 1
    (tmp_path / "err.sql").write_text(
        "CREATE VIEW v_err AS SELECT * FROM v_err;\n",
        encoding="utf-8",
    )
    assert cli.main(["check", str(tmp_path)]) == 1
    capsys.readouterr()

    # Unknown flag -> 2
    assert cli.main(["check", "--nonexistent-flag"]) == 2
    capsys.readouterr()


def test_conformance_governance_locks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify pare-spec governance-locks conformance cases."""
    # Case 1: inline cannot relax require_suppression_reason
    cfg1 = tmp_path / "cfg1.toml"
    cfg1.write_text(
        "[governance]\ninline_config = 'allow'\nrequire_suppression_reason = true\n",
        encoding="utf-8",
    )
    f1 = tmp_path / "c1.sql"
    f1.write_text(
        "-- /// pare\n-- [governance]\n-- require_suppression_reason = false\n-- ///\n"
        "-- pare: ignore-next-line dag/import-cycle\n"
        "CREATE VIEW v1 AS SELECT * FROM v1;\n",
        encoding="utf-8",
    )
    code1 = cli.main(["check", "--format", "json", "--config", str(cfg1), str(f1)])
    data1 = json.loads(capsys.readouterr().out)
    assert code1 == 1
    assert data1["diagnostics"][0]["severity"] == "error"
    assert data1["diagnostics"][0]["strength"] == "hard"

    # Case 2: inline cannot relax forbid_inline_suppressions
    cfg2 = tmp_path / "cfg2.toml"
    cfg2.write_text(
        "[governance]\ninline_config = 'allow'\nforbid_inline_suppressions = true\n",
        encoding="utf-8",
    )
    f2 = tmp_path / "c2.sql"
    f2.write_text(
        "-- /// pare\n-- [governance]\n-- forbid_inline_suppressions = false\n-- ///\n"
        "-- pare: ignore-next-line dag/import-cycle -- intentional\n"
        "CREATE VIEW v2 AS SELECT * FROM v2;\n",
        encoding="utf-8",
    )
    code2 = cli.main(["check", "--format", "json", "--config", str(cfg2), str(f2)])
    data2 = json.loads(capsys.readouterr().out)
    assert code2 == 1
    assert data2["diagnostics"][0]["severity"] == "error"
    assert data2["diagnostics"][0]["strength"] == "hard"

    # Case 3: inline CAN override non-governance rule
    cfg3 = tmp_path / "cfg3.toml"
    cfg3.write_text(
        "[governance]\ninline_config = 'allow'\n[rules.dag]\nimport-cycle = 'error'\n",
        encoding="utf-8",
    )
    f3 = tmp_path / "c3.sql"
    f3.write_text(
        "-- /// pare\n-- [rules.dag]\n-- import-cycle = 'warn'\n-- ///\n"
        "CREATE VIEW v3 AS SELECT * FROM v3;\n",
        encoding="utf-8",
    )
    code3 = cli.main(["check", "--format", "json", "--config", str(cfg3), str(f3)])
    data3 = json.loads(capsys.readouterr().out)
    assert code3 == 0
    assert data3["diagnostics"][0]["severity"] == "warning"
    assert data3["diagnostics"][0]["strength"] == "strong"


def test_conformance_suppression_visibility(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify pare-spec suppression-visibility conformance cases."""
    # Unreasoned -> warning/strong
    f1 = tmp_path / "s1.sql"
    f1.write_text(
        "CREATE VIEW v1 AS SELECT * FROM v1; -- pare: ignore dag/import-cycle\n",
        encoding="utf-8",
    )
    assert cli.main(["check", "--format", "json", str(f1)]) == 0
    d1 = json.loads(capsys.readouterr().out)
    assert d1["diagnostics"][0]["suppressed"] is True
    assert d1["diagnostics"][0]["suppression_reason"] is None
    assert d1["diagnostics"][0]["severity"] == "warning"
    assert d1["diagnostics"][0]["strength"] == "strong"
    assert d1["summary"]["suppressed_unreasoned"] == 1

    # Blank reason -> treated as unreasoned
    f2 = tmp_path / "s2.sql"
    f2.write_text(
        "CREATE VIEW v2 AS SELECT * FROM v2; -- pare: ignore dag/import-cycle --    \n",
        encoding="utf-8",
    )
    assert cli.main(["check", "--format", "json", str(f2)]) == 0
    d2 = json.loads(capsys.readouterr().out)
    assert d2["diagnostics"][0]["suppression_reason"] is None
    assert d2["diagnostics"][0]["severity"] == "warning"
    assert d2["diagnostics"][0]["strength"] == "strong"

    # Reasoned + wildcard -> note/weak
    f3 = tmp_path / "s3.sql"
    f3.write_text(
        "-- pare: file-ignore dag/* -- intentional recursive view fixture\n"
        "CREATE VIEW v3 AS SELECT * FROM v3;\n",
        encoding="utf-8",
    )
    assert cli.main(["check", "--format", "json", str(f3)]) == 0
    d3 = json.loads(capsys.readouterr().out)
    assert d3["diagnostics"][0]["suppressed"] is True
    assert d3["diagnostics"][0]["suppression_reason"] == "intentional recursive view fixture"
    assert d3["diagnostics"][0]["severity"] == "note"
    assert d3["diagnostics"][0]["strength"] == "weak"
    assert d3["summary"]["suppressed_reasoned"] == 1


def test_conformance_tautological_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify pare-spec tautological-check conformance cases for SQL predicates."""
    bad = tmp_path / "taut.sql"
    bad.write_text(
        "SELECT * FROM t WHERE x = x AND 1 = 1 AND TRUE;\n",
        encoding="utf-8",
    )
    code = cli.main(["check", "--format", "json", str(bad)])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert [d["rule_id"] for d in data["diagnostics"]] == ["hygiene/tautological-check"] * 3

    good = tmp_path / "clean.sql"
    good.write_text("SELECT * FROM t WHERE got = want;\n", encoding="utf-8")
    assert cli.main(["check", "--format", "json", str(good)]) == 0
    clean_data = json.loads(capsys.readouterr().out)
    assert clean_data["diagnostics"] == []
