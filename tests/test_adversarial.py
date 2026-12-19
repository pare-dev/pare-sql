"""Adversarial, cross-dialect, determinism, and scale tests for pare-sql."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pare_sql import cli
from pare_sql.config import PareConfig
from pare_sql.lexer import tokenize
from pare_sql.parser import parse_sql
from pare_sql.rules.dag import check_dag_cycles
from pare_sql.rules.hygiene import check_hygiene


def test_dollar_quoted_strings_ignore_fake_sql_and_directives(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fake CREATE VIEW, WHERE 1 = 1, and -- pare: inside dollar quotes must be ignored."""
    sql = """
    CREATE VIEW clean_fn AS
    SELECT
        $$CREATE VIEW fake_loop AS SELECT * FROM fake_loop; WHERE 1 = 1;$$ AS s1,
        $body$
        -- pare: file-ignore dag/*
        SELECT * FROM t WHERE x = x AND TRUE;
        $body$ AS s2
    FROM raw.events;
    """
    target = tmp_path / "dollar.sql"
    target.write_text(sql, encoding="utf-8")

    code = cli.main(["check", "--format", "json", "--fail-on-warn", str(target)])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["diagnostics"] == []


def test_comments_ignore_fake_keywords_quotes_and_parens() -> None:
    """Block and line comments with fake keywords, quotes, and unmatched parens are ignored."""
    sql = """
    /* CREATE VIEW fake AS SELECT * FROM fake; WHERE 1 = 1; ((( 'unclosed */
    -- SELECT * FROM t WHERE TRUE; ) ) ) "unclosed
    CREATE VIEW real_view AS
    SELECT id FROM raw.items WHERE active = 1;
    """
    parsed = parse_sql(sql)
    assert [v.name for v in parsed.views] == ["real_view"]
    assert check_hygiene({"c.sql": tokenize(sql)}, PareConfig(), {}) == []


def test_schema_qualified_mixed_case_cycle_detection() -> None:
    """Quoted mixed-case schema.view names normalize identically to unquoted lowercase."""
    sql_a = 'CREATE VIEW "MySchema"."MyView" AS SELECT * FROM myschema.other_view;\n'
    sql_b = 'CREATE VIEW myschema."OTHER_VIEW" AS SELECT * FROM myschema.myview;\n'
    parsed = {"a.sql": parse_sql(sql_a), "b.sql": parse_sql(sql_b)}
    diags = check_dag_cycles(parsed, PareConfig(), {})
    assert len(diags) == 1
    assert diags[0].rule_id == "dag/import-cycle"
    assert "myschema.myview -> myschema.other_view -> myschema.myview" in diags[0].message


def test_deeply_nested_ctes_and_cross_dialect_smoke(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify nested CTEs/subqueries and SQLite/MySQL/Postgres syntax pass cleanly."""
    sql = """
    CREATE MATERIALIZED VIEW analytics.cross_dialect AS
    WITH level1 AS (
        SELECT [user_id], `event_type`
        FROM raw.events
        WHERE event_type = 'click'
    ),
    level2 AS (
        SELECT user_id
        FROM (
            SELECT user_id FROM level1 WHERE user_id IS NOT NULL
        ) sub
    )
    SELECT user_id FROM level2;
    """
    target = tmp_path / "dialect.sql"
    target.write_text(sql, encoding="utf-8")
    code = cli.main(["check", "--format", "json", "--fail-on-warn", str(target)])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["diagnostics"] == []


def test_determinism_and_line_independent_fingerprints(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Running check twice produces byte-identical JSON; shifting lines preserves fingerprints."""
    sql_file = tmp_path / "det.sql"
    base_sql = (
        "CREATE VIEW v_a AS SELECT * FROM v_b;\n"
        "CREATE VIEW v_b AS SELECT * FROM v_a;\n"
        "SELECT * FROM t WHERE 1 = 1;\n"
    )
    sql_file.write_text(base_sql, encoding="utf-8")

    assert cli.main(["check", "--format", "json", str(tmp_path)]) == 1
    out1 = capsys.readouterr().out
    assert cli.main(["check", "--format", "json", str(tmp_path)]) == 1
    out2 = capsys.readouterr().out
    assert out1 == out2

    fps_before = [d["fingerprint"] for d in json.loads(out1)["diagnostics"]]
    sql_file.write_text("\n\n\n" + base_sql, encoding="utf-8")
    assert cli.main(["check", "--format", "json", str(tmp_path)]) == 1
    fps_after = [d["fingerprint"] for d in json.loads(capsys.readouterr().out)["diagnostics"]]
    assert fps_before == fps_after


def test_scale_synthetic_dag_35_views(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A 35-view interconnected SQL directory executes quickly and deterministically."""
    for i in range(35):
        ref = "raw.base_table" if i == 0 else f"analytics.v_{i - 1:02d}"
        (tmp_path / f"v_{i:02d}.sql").write_text(
            f"CREATE VIEW analytics.v_{i:02d} AS SELECT id, val_{i} FROM {ref};\n",
            encoding="utf-8",
        )

    start = time.monotonic()
    code = cli.main(["check", "--format", "json", "--fail-on-warn", str(tmp_path)])
    elapsed = time.monotonic() - start
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["diagnostics"] == []
    assert elapsed < 5.0
