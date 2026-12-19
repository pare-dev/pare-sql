"""Unit tests for SQL CTE and subquery deduplication rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from pare_sql import cli
from pare_sql.config import DedupRulesConfig, PareConfig, load_config
from pare_sql.directives import parse_directives
from pare_sql.lexer import tokenize
from pare_sql.rules.dedup import check_dedup, normalize_tokens


def test_normalize_tokens_ignores_comments_case_and_quotes() -> None:
    """Verify token normalization strips comments and normalizes keyword/ident casing."""
    t1 = tokenize("-- cmt\nselect \"User_ID\", count(*) from raw.Users where active = 1")
    t2 = tokenize("SELECT user_id, COUNT(*) FROM raw.users /* x */ WHERE ACTIVE = 1")
    assert normalize_tokens(t1) == normalize_tokens(t2)


def test_duplicate_cte_across_files_and_threshold() -> None:
    """Verify cross-file duplicate CTEs are flagged while trivial CTEs below threshold pass."""
    sql_a = """
    WITH active_users AS (
        SELECT id, email FROM raw.users WHERE status = 'active'
    )
    SELECT * FROM active_users;
    """
    sql_b = """
    -- different formatting and casing
    with RECURSIVE active_copy(id, email) as NOT MATERIALIZED (
        select "ID", email
        from raw.users
        where status = 'active'
    )
    select * from active_copy;
    """
    file_tokens = {"a.sql": tokenize(sql_a), "b.sql": tokenize(sql_b)}
    diags = check_dedup(file_tokens, PareConfig(), {})
    assert len(diags) == 1
    d = diags[0]
    assert d.rule_id == "dedup/duplicate-cte"
    assert d.severity == "warning"
    assert d.strength == "strong"
    assert d.file == "b.sql"
    assert "active_copy" in d.message
    assert "active_users" in d.message
    assert d.fingerprint.startswith("sha256:")

    # Trivial CTEs below min_tokens are not flagged
    trivial = {
        "a.sql": tokenize("WITH t1 AS (SELECT 1) SELECT * FROM t1;"),
        "b.sql": tokenize("WITH t2 AS (SELECT 1) SELECT * FROM t2;"),
    }
    assert check_dedup(trivial, PareConfig(), {}) == []


def test_duplicate_subquery_and_edge_cases() -> None:
    """Verify duplicate non-trivial subqueries are flagged and partial syntax is safe."""
    sql = """
    SELECT * FROM (SELECT id, name FROM raw.orders WHERE total > 100) q1
    JOIN (SELECT id, name FROM raw.orders WHERE total > 100) q2 ON q1.id = q2.id;
    """
    diags = check_dedup({"q.sql": tokenize(sql)}, PareConfig(), {})
    assert len(diags) == 1
    assert diags[0].rule_id == "dedup/duplicate-subquery"
    assert diags[0].severity == "warning"

    # Suppressed with off override -> no diagnostic
    off_cfg = PareConfig(dedup=DedupRulesConfig(duplicate_subquery="off"))
    assert check_dedup({"q.sql": tokenize(sql)}, off_cfg, {}) == []

    # Partial / malformed WITH and trivial subquery do not crash
    edge_sql = """
    WITH bad SELECT 1;
    WITH bad2 AS SELECT 1;
    WITH a AS (SELECT (1)), b AS (SELECT 2) SELECT * FROM (SELECT 1) t;
    SELECT * FROM (SELECT id, name FROM raw.orders WHERE total > 100
    """
    assert check_dedup({"e.sql": tokenize(edge_sql)}, PareConfig(), {}) == []
    assert check_dedup({"t.sql": tokenize("WITH a AS (SELECT 1),")}, PareConfig(), {}) == []


def test_dedup_config_validation_and_cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify min_tokens validation and CLI integration for dedup rules."""
    bad = tmp_path / "bad.toml"
    bad.write_text("[rules.dedup]\nmin_tokens = 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="min_tokens"):
        load_config(tmp_path, config_path=bad)

    f1 = tmp_path / "a.sql"
    f2 = tmp_path / "b.sql"
    f1.write_text(
        "WITH c1 AS (SELECT id, name FROM raw.users WHERE active = 1) SELECT * FROM c1;\n",
        encoding="utf-8",
    )
    f2.write_text(
        "-- pare: ignore-next-line dedup/duplicate-cte -- intentional mirror\n"
        "WITH c2 AS (SELECT id, name FROM raw.users WHERE active = 1) SELECT * FROM c2;\n",
        encoding="utf-8",
    )
    fdir = parse_directives(tokenize(f2.read_text(encoding="utf-8")))
    assert len(fdir.directives) == 1
    assert cli.main(["check", "--format", "json", str(tmp_path)]) == 0
    assert "dedup/duplicate-cte" in capsys.readouterr().out
