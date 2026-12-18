"""Deterministic single-pass stdlib SQL lexer."""

from __future__ import annotations

from dataclasses import dataclass

SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "ALL",
        "AND",
        "AS",
        "BY",
        "CASE",
        "CREATE",
        "CROSS",
        "DISTINCT",
        "ELSE",
        "END",
        "EXCEPT",
        "EXISTS",
        "FALSE",
        "FROM",
        "FULL",
        "GROUP",
        "HAVING",
        "IF",
        "IN",
        "INNER",
        "INTERSECT",
        "INTO",
        "IS",
        "JOIN",
        "LEFT",
        "LIMIT",
        "MATERIALIZED",
        "NATURAL",
        "NOT",
        "NULL",
        "ON",
        "OR",
        "ORDER",
        "OUTER",
        "RECURSIVE",
        "REPLACE",
        "RIGHT",
        "SELECT",
        "TABLE",
        "TEMP",
        "TEMPORARY",
        "THEN",
        "TRUE",
        "UNION",
        "USING",
        "VIEW",
        "WHEN",
        "WHERE",
        "WITH",
    }
)

_TWO_CHAR_OPS: frozenset[str] = frozenset({"<>", "!=", "<=", ">=", "||", "::"})
_PUNCT_CHARS: frozenset[str] = frozenset({"(", ")", ",", ";", "."})


@dataclass(frozen=True)
class Token:
    """A single lexed SQL token with 1-based source coordinates."""

    kind: str
    text: str
    line: int
    col: int
    end_line: int
    end_col: int


def _advance(source: str, pos: int, line: int, col: int) -> tuple[int, int, int]:
    """Advance one character, updating 1-based line and column."""
    if source[pos] == "\n":
        return pos + 1, line + 1, 1
    return pos + 1, line, col + 1


def _scan_quoted(
    source: str,
    pos: int,
    line: int,
    col: int,
    quote: str,
) -> tuple[str, int, int, int, int, int]:
    """Scan a quoted string or identifier with doubled-quote escaping."""
    start = pos
    pos, line, col = _advance(source, pos, line, col)
    end_line, end_col = line, col
    n = len(source)
    while pos < n:
        ch = source[pos]
        end_line, end_col = line, col
        pos, line, col = _advance(source, pos, line, col)
        if ch == quote:
            if pos < n and source[pos] == quote:
                end_line, end_col = line, col
                pos, line, col = _advance(source, pos, line, col)
                continue
            break
    return source[start:pos], pos, line, col, end_line, end_col


def _scan_dollar_tag(source: str, pos: int) -> str | None:
    """Return a dollar-quote delimiter like '$$' or '$tag$' if present at pos."""
    n = len(source)
    i = pos + 1
    while i < n and (source[i].isalnum() or source[i] == "_"):
        i += 1
    if i < n and source[i] == "$":
        return source[pos : i + 1]
    return None


def _scan_dollar_quoted(
    source: str,
    pos: int,
    line: int,
    col: int,
    tag: str,
) -> tuple[str, int, int, int, int, int]:
    """Scan a PostgreSQL-style dollar-quoted string literal."""
    start = pos
    close_idx = source.find(tag, pos + len(tag))
    stop = len(source) if close_idx == -1 else close_idx + len(tag)
    end_line, end_col = line, col
    while pos < stop:
        end_line, end_col = line, col
        pos, line, col = _advance(source, pos, line, col)
    return source[start:stop], pos, line, col, end_line, end_col


def tokenize(source: str) -> list[Token]:
    """Tokenize SQL source into a deterministic list of Tokens."""
    tokens: list[Token] = []
    n = len(source)
    pos = 0
    line = 1
    col = 1

    while pos < n:
        ch = source[pos]

        if ch.isspace():
            pos, line, col = _advance(source, pos, line, col)
            continue

        start_pos, start_line, start_col = pos, line, col

        # Line comment: -- ...
        if ch == "-" and pos + 1 < n and source[pos + 1] == "-":
            end_line, end_col = line, col
            while pos < n and source[pos] != "\n":
                end_line, end_col = line, col
                pos, line, col = _advance(source, pos, line, col)
            tokens.append(
                Token("COMMENT", source[start_pos:pos], start_line, start_col, end_line, end_col)
            )
            continue

        # Block comment: /* ... */
        if ch == "/" and pos + 1 < n and source[pos + 1] == "*":
            pos, line, col = _advance(source, pos, line, col)
            pos, line, col = _advance(source, pos, line, col)
            end_line, end_col = line, col
            while pos < n:
                if source[pos] == "*" and pos + 1 < n and source[pos + 1] == "/":
                    pos, line, col = _advance(source, pos, line, col)
                    end_line, end_col = line, col
                    pos, line, col = _advance(source, pos, line, col)
                    break
                end_line, end_col = line, col
                pos, line, col = _advance(source, pos, line, col)
            tokens.append(
                Token("COMMENT", source[start_pos:pos], start_line, start_col, end_line, end_col)
            )
            continue

        # Single-quoted string
        if ch == "'":
            text, pos, line, col, end_line, end_col = _scan_quoted(source, pos, line, col, "'")
            tokens.append(Token("STRING", text, start_line, start_col, end_line, end_col))
            continue

        # Double-quoted or backtick-quoted identifier
        if ch in {'"', "`"}:
            text, pos, line, col, end_line, end_col = _scan_quoted(source, pos, line, col, ch)
            tokens.append(Token("IDENT", text, start_line, start_col, end_line, end_col))
            continue

        # Bracket-quoted identifier: [col]
        if ch == "[":
            end_line, end_col = line, col
            while pos < n:
                end_line, end_col = line, col
                cur = source[pos]
                pos, line, col = _advance(source, pos, line, col)
                if cur == "]":
                    break
            tokens.append(
                Token("IDENT", source[start_pos:pos], start_line, start_col, end_line, end_col)
            )
            continue

        # Dollar-quoted string: $$...$$ or $tag$...$tag$
        if ch == "$":
            tag = _scan_dollar_tag(source, pos)
            if tag is not None:
                text, pos, line, col, end_line, end_col = _scan_dollar_quoted(
                    source, pos, line, col, tag
                )
                tokens.append(Token("STRING", text, start_line, start_col, end_line, end_col))
                continue

        # Number literal
        if ch.isdigit():
            end_line, end_col = line, col
            while pos < n and source[pos].isdigit():
                end_line, end_col = line, col
                pos, line, col = _advance(source, pos, line, col)
            if pos + 1 < n and source[pos] == "." and source[pos + 1].isdigit():
                pos, line, col = _advance(source, pos, line, col)
                while pos < n and source[pos].isdigit():
                    end_line, end_col = line, col
                    pos, line, col = _advance(source, pos, line, col)
            tokens.append(
                Token("NUMBER", source[start_pos:pos], start_line, start_col, end_line, end_col)
            )
            continue

        # Word (keyword or unquoted identifier)
        if ch.isalpha() or ch == "_":
            end_line, end_col = line, col
            while pos < n and (source[pos].isalnum() or source[pos] in {"_", "$"}):
                end_line, end_col = line, col
                pos, line, col = _advance(source, pos, line, col)
            text = source[start_pos:pos]
            kind = "KEYWORD" if text.upper() in SQL_KEYWORDS else "IDENT"
            tokens.append(Token(kind, text, start_line, start_col, end_line, end_col))
            continue

        # Two-character operators
        if pos + 1 < n and source[pos : pos + 2] in _TWO_CHAR_OPS:
            pos, line, col = _advance(source, pos, line, col)
            end_line, end_col = line, col
            pos, line, col = _advance(source, pos, line, col)
            tokens.append(
                Token("OP", source[start_pos:pos], start_line, start_col, end_line, end_col)
            )
            continue

        # Punctuation or single-character operator
        end_line, end_col = line, col
        pos, line, col = _advance(source, pos, line, col)
        kind = "PUNCT" if ch in _PUNCT_CHARS else "OP"
        tokens.append(Token(kind, ch, start_line, start_col, end_line, end_col))

    return tokens
