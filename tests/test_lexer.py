"""Unit tests for the stdlib SQL lexer."""

from __future__ import annotations

from pare_sql.lexer import tokenize


def test_tokenize_comments_and_positions() -> None:
    """Verify line and block comments preserve text and 1-based coordinates."""
    sql = "-- pare: ignore dag/import-cycle\n/* multi\nline */ SELECT 1;"
    tokens = tokenize(sql)
    assert tokens[0].kind == "COMMENT"
    assert tokens[0].text == "-- pare: ignore dag/import-cycle"
    assert (tokens[0].line, tokens[0].col, tokens[0].end_line, tokens[0].end_col) == (1, 1, 1, 32)

    assert tokens[1].kind == "COMMENT"
    assert tokens[1].text == "/* multi\nline */"
    assert (tokens[1].line, tokens[1].col, tokens[1].end_line, tokens[1].end_col) == (2, 1, 3, 7)

    assert tokens[2].kind == "KEYWORD"
    assert tokens[2].text == "SELECT"
    assert (tokens[2].line, tokens[2].col) == (3, 9)


def test_tokenize_quotes_dollar_numbers_and_ops() -> None:
    """Verify strings, quoted identifiers, dollar-quotes, numbers, and operators."""
    sql = (
        "SELECT 'a''b', \"My\"\"View\", `col`, [bracket], "
        "$$hello$$, $tag$world$tag$, 42, 3.14, $1 <> 2 != 3 <= 4 >= 5 || 'x'::text;"
    )
    tokens = tokenize(sql)
    kinds_texts = [(t.kind, t.text) for t in tokens]
    assert ("STRING", "'a''b'") in kinds_texts
    assert ("IDENT", '"My""View"') in kinds_texts
    assert ("IDENT", "`col`") in kinds_texts
    assert ("IDENT", "[bracket]") in kinds_texts
    assert ("STRING", "$$hello$$") in kinds_texts
    assert ("STRING", "$tag$world$tag$") in kinds_texts
    assert ("NUMBER", "42") in kinds_texts
    assert ("NUMBER", "3.14") in kinds_texts
    assert ("OP", "$") in kinds_texts
    assert ("OP", "<>") in kinds_texts
    assert ("OP", "!=") in kinds_texts
    assert ("OP", "<=") in kinds_texts
    assert ("OP", ">=") in kinds_texts
    assert ("OP", "||") in kinds_texts
    assert ("OP", "::") in kinds_texts
    assert ("PUNCT", ";") in kinds_texts


def test_tokenize_unterminated_constructs() -> None:
    """Verify unterminated block comments, quotes, brackets, and dollar quotes do not crash."""
    assert tokenize("/* unterminated")[0].kind == "COMMENT"
    assert tokenize("'unterminated")[0].kind == "STRING"
    assert tokenize("[unterminated")[0].kind == "IDENT"
    assert tokenize("$$unterminated")[0].kind == "STRING"
