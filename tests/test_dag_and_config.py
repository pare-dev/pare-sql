"""Unit tests for config loading, discovery, directives, and dag/import-cycle."""

from __future__ import annotations

from pathlib import Path

import pytest

from pare_sql import cli
from pare_sql.config import PareConfig, discover_sql_files, find_config_file, load_config
from pare_sql.directives import parse_directives
from pare_sql.lexer import tokenize
from pare_sql.parser import parse_sql
from pare_sql.rules.dag import check_dag_cycles


def test_discover_sql_files_prunes_junk_and_excludes(tmp_path: Path) -> None:
    """Verify .sql discovery prunes junk dirs and respects exclude globs."""
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "a.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (tmp_path / "models" / "ignore.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (tmp_path / "models" / "readme.txt").write_text("hi\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "bad.sql").write_text("SELECT 1;\n", encoding="utf-8")

    files = discover_sql_files(
        [
            tmp_path,
            tmp_path / "models" / "a.sql",
            tmp_path / "models" / "readme.txt",
            tmp_path / "nonexistent.sql",
        ],
        exclude=["**/ignore.sql"],
    )
    assert files == [(tmp_path / "models" / "a.sql").resolve()]


def test_config_discovery_and_validation(tmp_path: Path) -> None:
    """Verify pare.toml discovery, [rules.coverage] silence, and validation errors."""
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "sql"
    sub.mkdir()
    assert find_config_file(sub) is None
    assert load_config(sub) == PareConfig()

    cfg = tmp_path / "pare.toml"
    cfg.write_text(
        """
version = 1
[project]
exclude = ["**/generated/**"]
[governance]
inline_config = "allow"
[rules.coverage]
project_min = 90.0
[languages.sql]
dialect = "postgres"
""",
        encoding="utf-8",
    )
    sql_file = sub / "v.sql"
    sql_file.write_text("SELECT 1;\n", encoding="utf-8")
    loaded = load_config(sql_file)
    assert loaded.dialect == "postgres"
    assert loaded.exclude == ("**/generated/**",)

    # Invalid TOML / invalid keys raise ValueError
    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("[invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Failed to load config"):
        load_config(tmp_path, config_path=bad_toml)

    bad_exclude = tmp_path / "bad_ex.toml"
    bad_exclude.write_text('[project]\nexclude = "not-a-list"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="exclude"):
        load_config(tmp_path, config_path=bad_exclude)

    bad_dialect = tmp_path / "bad_d.toml"
    bad_dialect.write_text('[languages.sql]\ndialect = ""\n', encoding="utf-8")
    with pytest.raises(ValueError, match="dialect"):
        load_config(tmp_path, config_path=bad_dialect)

    bad_sev = tmp_path / "bad_s.toml"
    bad_sev.write_text('[rules.dag]\nimport-cycle = "fatal"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="import-cycle"):
        load_config(tmp_path, config_path=bad_sev)


def test_dag_view_cycle_and_stable_fingerprint() -> None:
    """Verify cross-file view cycles are flagged with line-independent fingerprints."""
    sql_a = "CREATE VIEW v_a AS SELECT * FROM v_b;\n"
    sql_b = "CREATE VIEW v_b AS SELECT * FROM v_a;\n"
    parsed = {"a.sql": parse_sql(sql_a), "b.sql": parse_sql(sql_b)}
    diags = check_dag_cycles(parsed, PareConfig(), {})
    assert len(diags) == 1
    d = diags[0]
    assert d.rule_id == "dag/import-cycle"
    assert d.severity == "error"
    assert d.strength == "hard"
    assert d.file == "a.sql"
    assert "v_a -> v_b -> v_a" in d.message
    assert d.fingerprint.startswith("sha256:")
    assert len(d.fingerprint) == 71

    # Adding blank lines shifts line numbers but MUST NOT change fingerprint
    parsed_shifted = {"a.sql": parse_sql("\n\n" + sql_a), "b.sql": parse_sql(sql_b)}
    diags_shifted = check_dag_cycles(parsed_shifted, PareConfig(), {})
    assert diags_shifted[0].line == 3
    assert diags_shifted[0].fingerprint == d.fingerprint


def test_dag_cte_recursive_vs_true_cycle() -> None:
    """Verify WITH RECURSIVE self-reference passes while non-recursive/mutual CTE cycles fail."""
    recursive_ok = """
    WITH RECURSIVE nums AS (
        SELECT 1 AS n
        UNION ALL
        SELECT n + 1 FROM nums
    )
    SELECT * FROM nums;
    """
    assert check_dag_cycles({"ok.sql": parse_sql(recursive_ok)}, PareConfig(), {}) == []

    mutual_bad = """
    CREATE VIEW v_bad AS
    WITH c1 AS (SELECT * FROM c2),
         c2 AS (SELECT * FROM c1)
    SELECT * FROM c1;
    """
    diags = check_dag_cycles({"bad.sql": parse_sql(mutual_bad)}, PareConfig(), {})
    assert len(diags) == 1
    assert "c1 -> c2 -> c1" in diags[0].message

    standalone_self_bad = "WITH self_cte AS (SELECT * FROM self_cte) SELECT * FROM self_cte;\n"
    diags_self = check_dag_cycles({"s.sql": parse_sql(standalone_self_bad)}, PareConfig(), {})
    assert len(diags_self) == 1
    assert "self_cte -> self_cte" in diags_self[0].message


def test_directives_disable_enable_and_metadata_edge_cases() -> None:
    """Verify disable/enable ranges, ignore-next-line, and off/note/bad metadata blocks."""
    sql = """-- /// pare
-- [rules.dag]
-- import-cycle = "off"
-- ///
-- pare: disable dag/import-cycle -- legacy
CREATE VIEW v_a AS SELECT * FROM v_a;
-- pare: enable dag/import-cycle
"""
    fdir = parse_directives(tokenize(sql))
    assert fdir.rule_overrides == {"dag/import-cycle": "off"}
    assert check_dag_cycles({"a.sql": parse_sql(sql)}, PareConfig(), {"a.sql": fdir}) == []

    # Bad metadata TOML is ignored cleanly; disable + enable + ignore-next-line work
    sql2 = """-- regular SQL comment
-- pare: ignore dedup/exact-ast-clone
-- /// pare
-- [broken
-- ///
-- /// pare
-- rules = "not-a-dict"
-- ///
-- /// pare
-- [rules]
-- bad_ns = "not-a-dict"
-- [rules.dag]
-- bad_val = 123
-- ///
-- pare: ignore-next-line dag/import-cycle -- intentional
CREATE VIEW v_a AS SELECT * FROM v_a;
"""
    fdir2 = parse_directives(tokenize(sql2))
    diags2 = check_dag_cycles({"a.sql": parse_sql(sql2)}, PareConfig(), {"a.sql": fdir2})
    assert len(diags2) == 1
    assert diags2[0].severity == "note"
    assert diags2[0].suppression_reason == "intentional"

    # Diamond acyclic graph covers Tarjan visited-off-stack branch; CTE off override covers diag is None
    diamond = {
        "a.sql": parse_sql("CREATE VIEW a AS SELECT * FROM b JOIN c ON 1=1;\n"),
        "b.sql": parse_sql("CREATE VIEW b AS SELECT * FROM c;\n"),
        "c.sql": parse_sql("CREATE VIEW c AS SELECT 1;\n"),
    }
    assert check_dag_cycles(diamond, PareConfig(), {}) == []

    cte_off_sql = """-- /// pare
-- [rules.dag]
-- import-cycle = "off"
-- ///
WITH a AS (SELECT * FROM a) SELECT * FROM a;
"""
    fdir_off = parse_directives(tokenize(cte_off_sql))
    assert check_dag_cycles({"x.sql": parse_sql(cte_off_sql)}, PareConfig(), {"x.sql": fdir_off}) == []

    # inline_config = "forbid" ignores inline rule overrides
    forbid_cfg = PareConfig(governance=load_config(Path("/nonexistent")).governance.__class__(inline_config="forbid"))
    diags_forbid = check_dag_cycles({"x.sql": parse_sql(cte_off_sql)}, forbid_cfg, {"x.sql": fdir_off})
    assert len(diags_forbid) == 1
    assert diags_forbid[0].severity == "error"

    # Disable active on cycle, then re-enabled before a second cycle
    sql3 = """-- pare: disable dag/import-cycle -- temp
WITH a AS (SELECT * FROM a) SELECT * FROM a;
-- pare: enable dag/import-cycle
WITH b AS (SELECT * FROM b) SELECT * FROM b;
"""
    fdir3 = parse_directives(tokenize(sql3))
    diags3 = check_dag_cycles({"a.sql": parse_sql(sql3)}, PareConfig(), {"a.sql": fdir3})
    assert len(diags3) == 2
    assert diags3[0].severity == "note"
    assert diags3[1].severity == "error"

    # Note base severity without suppression
    sql4 = """-- /// pare
-- [rules.dag]
-- import-cycle = "note"
-- ///
WITH a AS (SELECT * FROM a) SELECT * FROM a;
"""
    fdir4 = parse_directives(tokenize(sql4))
    diags4 = check_dag_cycles({"a.sql": parse_sql(sql4)}, PareConfig(), {"a.sql": fdir4})
    assert diags4[0].severity == "note"
    assert diags4[0].suppressed is False


def test_cli_check_text_and_config_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI text formatting on violations, single-file target, and config error exit 2."""
    sql_file = tmp_path / "cycle.sql"
    sql_file.write_text("CREATE VIEW v_a AS SELECT * FROM v_a;\n", encoding="utf-8")

    code = cli.main(["check", str(sql_file)])
    out = capsys.readouterr().out
    assert code == 1
    assert "error [dag/import-cycle]" in out

    # Relative path fallback when target is outside base_dir
    sub = tmp_path / "sub"
    sub.mkdir()
    sub_sql = sub / "a.sql"
    sub_sql.write_text("CREATE VIEW v_a AS SELECT * FROM v_a;\n", encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    other_sql = other / "b.sql"
    other_sql.write_text("CREATE VIEW v_b AS SELECT * FROM v_b;\n", encoding="utf-8")
    assert cli.main(["check", str(sub_sql), str(other_sql)]) == 1
    capsys.readouterr()

    # Invalid config returns exit 2
    bad_cfg = tmp_path / "bad.toml"
    bad_cfg.write_text("[bad\n", encoding="utf-8")
    code_err = cli.main(["check", "--config", str(bad_cfg), str(tmp_path)])
    assert code_err == 2
    assert "config error" in capsys.readouterr().err
