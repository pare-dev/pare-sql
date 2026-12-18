"""Lightweight stdlib structural SQL parser with optional sqlglot adapter."""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from dataclasses import dataclass

from pare_sql.lexer import Token, tokenize


@dataclass(frozen=True)
class CteDef:
    """A Common Table Expression definition and its referenced relations."""

    name: str
    recursive: bool
    line: int
    col: int
    end_line: int
    end_col: int
    refs: tuple[str, ...]


@dataclass(frozen=True)
class ViewDef:
    """A CREATE VIEW definition, its CTEs, and its external relation references."""

    name: str
    line: int
    col: int
    end_line: int
    end_col: int
    refs: tuple[str, ...]
    ctes: tuple[CteDef, ...]


@dataclass(frozen=True)
class ParsedFile:
    """Structured view and CTE definitions extracted from a SQL file."""

    views: tuple[ViewDef, ...]
    standalone_ctes: tuple[CteDef, ...]
    backend: str = "stdlib"


def normalize_ident(raw: str) -> str:
    """Normalize a quoted or unquoted SQL identifier to lowercase."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1].replace('""', '"').lower()
    if len(raw) >= 2 and raw[0] == "`" and raw[-1] == "`":
        return raw[1:-1].replace("``", "`").lower()
    if len(raw) >= 2 and raw[0] == "[" and raw[-1] == "]":
        return raw[1:-1].lower()
    return raw.lower()


def _is_kw(token: Token, word: str) -> bool:
    return token.kind == "KEYWORD" and token.text.upper() == word


def _read_qualified_name(tokens: Sequence[Token], idx: int) -> tuple[str, int] | None:
    """Read a possibly schema-qualified identifier starting at idx."""
    n = len(tokens)
    if idx >= n or tokens[idx].kind != "IDENT":
        return None
    parts = [normalize_ident(tokens[idx].text)]
    idx += 1
    while idx + 1 < n and tokens[idx].text == "." and tokens[idx + 1].kind == "IDENT":
        parts.append(normalize_ident(tokens[idx + 1].text))
        idx += 2
    return ".".join(parts), idx


def _extract_refs(tokens: Sequence[Token]) -> tuple[str, ...]:
    """Extract normalized FROM/JOIN relation references in deterministic order."""
    refs: list[str] = []
    seen: set[str] = set()
    n = len(tokens)
    i = 0
    while i < n:
        if _is_kw(tokens[i], "FROM") or _is_kw(tokens[i], "JOIN"):
            res = _read_qualified_name(tokens, i + 1)
            if res is not None:
                name, next_i = res
                if name not in seen:
                    seen.add(name)
                    refs.append(name)
                i = next_i
                continue
        i += 1
    return tuple(refs)


def _find_matching_paren(tokens: Sequence[Token], open_idx: int) -> int:
    """Return index of the closing ')' matching open_idx, or len(tokens) - 1."""
    depth = 0
    for i in range(open_idx, len(tokens)):
        if tokens[i].text == "(":
            depth += 1
        elif tokens[i].text == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(tokens) - 1


def _parse_with_ctes(tokens: Sequence[Token], idx: int) -> tuple[tuple[CteDef, ...], int]:
    """Parse a WITH [RECURSIVE] CTE chain starting at idx."""
    n = len(tokens)
    if idx >= n or not _is_kw(tokens[idx], "WITH"):
        return (), idx
    idx += 1
    recursive = False
    if idx < n and _is_kw(tokens[idx], "RECURSIVE"):
        recursive = True
        idx += 1

    ctes: list[CteDef] = []
    while idx < n:
        name_tok = tokens[idx]
        if name_tok.kind != "IDENT":
            break
        cte_name = normalize_ident(name_tok.text)
        idx += 1
        # Optional column list: cte_name(a, b)
        if idx < n and tokens[idx].text == "(":
            idx = _find_matching_paren(tokens, idx) + 1
        if idx >= n or not _is_kw(tokens[idx], "AS"):
            break
        idx += 1
        # Optional MATERIALIZED / NOT MATERIALIZED
        if idx < n and _is_kw(tokens[idx], "NOT"):
            idx += 1
        if idx < n and _is_kw(tokens[idx], "MATERIALIZED"):
            idx += 1
        if idx >= n or tokens[idx].text != "(":
            break
        close_idx = _find_matching_paren(tokens, idx)
        body_end = close_idx if tokens[close_idx].text == ")" else close_idx + 1
        body = tokens[idx + 1 : body_end]
        end_tok = tokens[close_idx]
        ctes.append(
            CteDef(
                name=cte_name,
                recursive=recursive,
                line=name_tok.line,
                col=name_tok.col,
                end_line=end_tok.end_line,
                end_col=end_tok.end_col,
                refs=_extract_refs(body),
            )
        )
        idx = close_idx + 1
        if idx < n and tokens[idx].text == ",":
            idx += 1
            continue
        break

    return tuple(ctes), idx


def _split_statements(tokens: Sequence[Token]) -> list[list[Token]]:
    """Split non-comment tokens into top-level SQL statements."""
    statements: list[list[Token]] = []
    current: list[Token] = []
    depth = 0
    for tok in tokens:
        if tok.kind == "COMMENT":
            continue
        if tok.text == "(":
            depth += 1
        elif tok.text == ")" and depth > 0:
            depth -= 1
        if tok.text == ";" and depth == 0:
            if current:
                statements.append(current)
                current = []
            continue
        current.append(tok)
    if current:
        statements.append(current)
    return statements


def _parse_view_statement(stmt: Sequence[Token]) -> ViewDef | None:
    """Parse a CREATE ... VIEW statement if stmt is one."""
    n = len(stmt)
    if n < 4 or not _is_kw(stmt[0], "CREATE"):
        return None
    idx = 1
    if idx + 1 < n and _is_kw(stmt[idx], "OR") and _is_kw(stmt[idx + 1], "REPLACE"):
        idx += 2
    if idx < n and (
        _is_kw(stmt[idx], "TEMP")
        or _is_kw(stmt[idx], "TEMPORARY")
        or _is_kw(stmt[idx], "MATERIALIZED")
    ):
        idx += 1
    if idx >= n or not _is_kw(stmt[idx], "VIEW"):
        return None
    idx += 1
    if (
        idx + 2 < n
        and _is_kw(stmt[idx], "IF")
        and _is_kw(stmt[idx + 1], "NOT")
        and _is_kw(stmt[idx + 2], "EXISTS")
    ):
        idx += 3
    name_res = _read_qualified_name(stmt, idx)
    if name_res is None:
        return None
    view_name, idx = name_res
    # Scan forward to AS
    while idx < n and not _is_kw(stmt[idx], "AS"):
        idx += 1
    if idx >= n:
        return None
    body = stmt[idx + 1 :]
    ctes, _ = _parse_with_ctes(body, 0)
    cte_names = {c.name for c in ctes}
    all_refs = _extract_refs(body)
    external_refs = tuple(r for r in all_refs if r not in cte_names)
    return ViewDef(
        name=view_name,
        line=stmt[0].line,
        col=stmt[0].col,
        end_line=stmt[-1].end_line,
        end_col=stmt[-1].end_col,
        refs=external_refs,
        ctes=ctes,
    )


def _try_sqlglot_parse(source: str, dialect: str) -> ParsedFile | None:
    """Optional sqlglot adapter hook; degrades cleanly to None when absent."""
    try:
        sqlglot = importlib.import_module("sqlglot")
    except ImportError:
        return None
    parsed = sqlglot.parse(source, read=dialect)
    if not parsed:
        return None
    return _parse_with_stdlib(source, backend=f"sqlglot:{dialect}")


def _parse_with_stdlib(source: str, *, backend: str = "stdlib") -> ParsedFile:
    """Parse SQL source using the built-in stdlib lexer and walker."""
    tokens = tokenize(source)
    views: list[ViewDef] = []
    standalone_ctes: list[CteDef] = []

    for stmt in _split_statements(tokens):
        view = _parse_view_statement(stmt)
        if view is not None:
            views.append(view)
            continue
        ctes, _ = _parse_with_ctes(stmt, 0)
        if ctes:
            standalone_ctes.extend(ctes)

    return ParsedFile(
        views=tuple(views),
        standalone_ctes=tuple(standalone_ctes),
        backend=backend,
    )


def parse_sql(source: str, *, dialect: str = "ansi") -> ParsedFile:
    """Parse SQL source, using optional sqlglot when non-ansi and installed."""
    if dialect != "ansi":
        adapted = _try_sqlglot_parse(source, dialect)
        if adapted is not None:
            return adapted
    return _parse_with_stdlib(source)
