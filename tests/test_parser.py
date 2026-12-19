"""Unit tests for the lightweight structural SQL parser and sqlglot adapter."""

from __future__ import annotations

import types

import pytest

from pare_sql import parser


def test_normalize_ident_variants() -> None:
    """Verify identifier normalization across quote styles."""
    assert parser.normalize_ident('"My""View"') == 'my"view'
    assert parser.normalize_ident("`My``View`") == "my`view"
    assert parser.normalize_ident("[MyView]") == "myview"
    assert parser.normalize_ident("Plain_Name") == "plain_name"


def test_parse_views_and_ctes() -> None:
    """Verify CREATE VIEW variants, WITH [RECURSIVE], and FROM/JOIN extraction."""
    sql = """
    CREATE OR REPLACE MATERIALIZED VIEW IF NOT EXISTS Analytics."Summary" AS
    WITH RECURSIVE tree(id) AS NOT MATERIALIZED (
        SELECT id FROM raw.nodes
        UNION ALL
        SELECT n.id FROM raw.nodes n JOIN tree t ON n.parent_id = t.id
    ),
    leaf AS MATERIALIZED (
        SELECT id FROM tree JOIN raw.nodes ON tree.id = raw.nodes.id
    )
    SELECT * FROM leaf JOIN analytics.base_view ON leaf.id = analytics.base_view.id;
    """
    parsed = parser.parse_sql(sql)
    assert parsed.backend == "stdlib"
    assert len(parsed.views) == 1
    view = parsed.views[0]
    assert view.name == "analytics.summary"
    assert view.refs == ("raw.nodes", "analytics.base_view")
    assert [c.name for c in view.ctes] == ["tree", "leaf"]
    assert view.ctes[0].recursive is True
    assert view.ctes[0].refs == ("raw.nodes", "tree")
    assert view.ctes[1].refs == ("tree", "raw.nodes")


def test_parse_standalone_cte_and_edge_cases() -> None:
    """Verify standalone CTEs and graceful handling of non-view / partial statements."""
    sql = """
    ;
    CREATE TABLE t (id INT);
    CREATE VIEW 123 AS SELECT 1;
    CREATE VIEW no_as SELECT 1;
    WITH bad AS SELECT 1;
    WITH a AS (SELECT * FROM (SELECT 1) sub), b(x) SELECT 1;
    WITH 123 AS (SELECT 1) SELECT 1;
    WITH unclosed AS (SELECT * FROM tbl
    """
    parsed = parser.parse_sql(sql)
    assert parsed.views == ()
    assert any(c.name == "a" for c in parsed.standalone_ctes)
    assert any(c.name == "unclosed" and c.refs == ("tbl",) for c in parsed.standalone_ctes)
    assert parser.parse_sql("WITH trailing AS (SELECT 1),").standalone_ctes[0].name == "trailing"


def test_parse_sql_optional_sqlglot_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify optional sqlglot hook degrades cleanly when absent and adapts when present."""
    sql = "CREATE TEMP VIEW v AS SELECT 1 FROM base;"

    # Explicitly simulate absent sqlglot -> degrades cleanly to stdlib
    def raise_import_error(_name: str) -> object:
        raise ImportError("sqlglot not installed")

    with monkeypatch.context() as ctx:
        ctx.setattr(parser.importlib, "import_module", raise_import_error)
        parsed_fallback = parser.parse_sql(sql, dialect="postgres")
    assert parsed_fallback.backend == "stdlib"
    assert len(parsed_fallback.views) == 1

    # Present sqlglot returning parsed statements -> marks sqlglot backend
    fake_mod = types.SimpleNamespace(parse=lambda _s, read: ["ast"])
    with monkeypatch.context() as ctx:
        ctx.setattr(parser.importlib, "import_module", lambda _name: fake_mod)
        parsed_adapted = parser.parse_sql(sql, dialect="snowflake")
    assert parsed_adapted.backend == "sqlglot:snowflake"
    assert parsed_adapted.views[0].name == "v"

    # Present sqlglot returning empty list -> degrades to stdlib
    empty_mod = types.SimpleNamespace(parse=lambda _s, read: [])
    with monkeypatch.context() as ctx:
        ctx.setattr(parser.importlib, "import_module", lambda _name: empty_mod)
        parsed_empty = parser.parse_sql(sql, dialect="snowflake")
    assert parsed_empty.backend == "stdlib"
