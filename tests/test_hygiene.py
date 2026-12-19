"""Unit tests for static SQL hygiene rules."""

from __future__ import annotations

from pare_sql.config import HygieneRulesConfig, PareConfig
from pare_sql.directives import parse_directives
from pare_sql.lexer import tokenize
from pare_sql.rules.hygiene import check_hygiene


def test_tautological_predicates() -> None:
    """Verify tautological literals and self/constant comparisons are flagged."""
    sql = """
    SELECT * FROM users
    WHERE 1 = 1
      AND x = x
      AND 'a' <> 'a'
      AND TRUE
      AND status = 'active'
    HAVING FALSE;
    """
    diags = check_hygiene({"q.sql": tokenize(sql)}, PareConfig(), {})
    rule_ids = [d.rule_id for d in diags]
    assert rule_ids == ["hygiene/tautological-check"] * 5
    assert all(d.severity == "error" for d in diags)

    # Off config suppresses all tautology diagnostics
    off_cfg = PareConfig(hygiene=HygieneRulesConfig(tautological_check="off"))
    assert check_hygiene({"q.sql": tokenize(sql)}, off_cfg, {}) == []

    # Trailing predicate introducer without operand does not crash
    assert check_hygiene({"t.sql": tokenize("SELECT * FROM t WHERE")}, PareConfig(), {}) == []


def test_case_when_duplicate_and_unreachable_branches() -> None:
    """Verify duplicate WHEN conditions and unreachable WHEN/ELSE after always-true."""
    sql = """
    SELECT
      CASE
        WHEN status = 1 THEN 'a'
        WHEN status = 1 THEN 'b'
        WHEN CASE WHEN x = 2 THEN 1 END = 1 THEN 'nested'
        WHEN 1 = 1 THEN 'always'
        WHEN status = 3 THEN 'dead_when'
        ELSE 'dead_else'
      END
    FROM orders;
    """
    diags = check_hygiene({"c.sql": tokenize(sql)}, PareConfig(), {})
    case_diags = [d for d in diags if d.rule_id == "hygiene/duplicate-case-branch"]
    assert len(case_diags) == 3
    assert "Duplicate CASE WHEN" in case_diags[0].message
    assert "Unreachable CASE WHEN" in case_diags[1].message
    assert "Unreachable CASE ELSE" in case_diags[2].message

    # Off config suppresses case branch diagnostics
    off_cfg = PareConfig(
        hygiene=HygieneRulesConfig(tautological_check="off", duplicate_case_branch="off")
    )
    assert check_hygiene({"c.sql": tokenize(sql)}, off_cfg, {}) == []

    # Nested CASE inside THEN, WHEN TRUE, and unterminated CASE WHEN
    nested_sql = """
    SELECT
      CASE
        WHEN status = 1 THEN CASE WHEN y = 2 THEN 'ok' END
        WHEN TRUE THEN 'always'
        ELSE 'dead'
      END,
      CASE WHEN incomplete
    FROM orders;
    """
    nested_diags = check_hygiene({"n.sql": tokenize(nested_sql)}, PareConfig(), {})
    assert any(d.rule_id == "hygiene/duplicate-case-branch" for d in nested_diags)


def test_duplicate_union_branches_and_suppression() -> None:
    """Verify duplicate UNION / UNION ALL branches are flagged and suppressible."""
    sql = """
    SELECT id FROM a
    UNION ALL
    SELECT id FROM b
    UNION DISTINCT
    SELECT id FROM a;
    SELECT (SELECT 1 UNION SELECT 2) FROM c;
    ;
    UNION
    """
    diags = check_hygiene({"u.sql": tokenize(sql)}, PareConfig(), {})
    union_diags = [d for d in diags if d.rule_id == "hygiene/duplicate-union-branch"]
    assert len(union_diags) == 1
    assert union_diags[0].severity == "warning"

    # Off config suppresses union diagnostics
    off_cfg = PareConfig(hygiene=HygieneRulesConfig(duplicate_union_branch="off"))
    assert check_hygiene({"u.sql": tokenize(sql)}, off_cfg, {}) == []

    # Inline suppression with reason downgrades to note/weak
    suppressed_sql = """
    SELECT id FROM a
    UNION ALL
    -- pare: ignore-next-line hygiene/duplicate-union-branch -- intentional doubling
    SELECT id FROM a;
    """
    toks = tokenize(suppressed_sql)
    fdir = parse_directives(toks)
    s_diags = check_hygiene({"u.sql": toks}, PareConfig(), {"u.sql": fdir})
    assert len(s_diags) == 1
    assert s_diags[0].severity == "note"
    assert s_diags[0].suppression_reason == "intentional doubling"
