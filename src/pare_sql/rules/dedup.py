"""Cross-file CTE and subquery deduplication rules for SQL."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pare_sql.config import PareConfig
from pare_sql.directives import FileDirectives
from pare_sql.lexer import Token
from pare_sql.parser import find_matching_paren, normalize_ident
from pare_sql.rules.common import Diagnostic, emit_diagnostic, make_fingerprint

RULE_DUPLICATE_CTE = "dedup/duplicate-cte"
RULE_DUPLICATE_SUBQUERY = "dedup/duplicate-subquery"


@dataclass(frozen=True)
class _SqlBlock:
    rel_path: str
    name: str
    line: int
    col: int
    end_line: int
    end_col: int
    body_hash: str


def normalize_tokens(tokens: Sequence[Token]) -> tuple[str, ...]:
    """Normalize non-comment SQL tokens for structural equivalence comparison."""
    out: list[str] = []
    for tok in tokens:
        if tok.kind == "COMMENT":
            continue
        if tok.kind == "KEYWORD":
            out.append(tok.text.upper())
        elif tok.kind == "IDENT":
            out.append(normalize_ident(tok.text))
        else:
            out.append(tok.text)
    return tuple(out)


def _hash_normalized(norm: Sequence[str]) -> str:
    return hashlib.sha256(" ".join(norm).encode("utf-8")).hexdigest()


def _extract_blocks(
    rel_path: str,
    tokens: Sequence[Token],
    min_tokens: int,
) -> tuple[list[_SqlBlock], list[_SqlBlock]]:
    """Extract normalized CTE and subquery blocks above min_tokens."""
    code = [t for t in tokens if t.kind != "COMMENT"]
    n = len(code)
    ctes: list[_SqlBlock] = []
    subqueries: list[_SqlBlock] = []
    cte_parens: set[int] = set()

    i = 0
    while i < n:
        if code[i].kind == "KEYWORD" and code[i].text.upper() == "WITH":
            j = i + 1
            if j < n and code[j].kind == "KEYWORD" and code[j].text.upper() == "RECURSIVE":
                j += 1
            while j < n and code[j].kind == "IDENT":
                name_tok = code[j]
                cte_name = normalize_ident(name_tok.text)
                j += 1
                if j < n and code[j].text == "(":
                    j = find_matching_paren(code, j) + 1
                if j >= n or not (code[j].kind == "KEYWORD" and code[j].text.upper() == "AS"):
                    break
                j += 1
                if j < n and code[j].kind == "KEYWORD" and code[j].text.upper() == "NOT":
                    j += 1
                if j < n and code[j].kind == "KEYWORD" and code[j].text.upper() == "MATERIALIZED":
                    j += 1
                if j >= n or code[j].text != "(":
                    break
                close_j = find_matching_paren(code, j)
                cte_parens.add(j)
                norm = normalize_tokens(code[j + 1 : close_j])
                if len(norm) >= min_tokens:
                    ctes.append(
                        _SqlBlock(
                            rel_path=rel_path,
                            name=cte_name,
                            line=name_tok.line,
                            col=name_tok.col,
                            end_line=code[close_j].end_line,
                            end_col=code[close_j].end_col,
                            body_hash=_hash_normalized(norm),
                        )
                    )
                j = close_j + 1
                if j < n and code[j].text == ",":
                    j += 1
                    continue
                break
        i += 1

    for idx, tok in enumerate(code):
        if tok.text != "(" or idx in cte_parens:
            continue
        if idx + 1 < n and code[idx + 1].kind == "KEYWORD" and code[idx + 1].text.upper() in {
            "SELECT",
            "WITH",
        }:
            close_idx = find_matching_paren(code, idx)
            norm = normalize_tokens(code[idx + 1 : close_idx])
            if len(norm) >= min_tokens:
                subqueries.append(
                    _SqlBlock(
                        rel_path=rel_path,
                        name="subquery",
                        line=tok.line,
                        col=tok.col,
                        end_line=code[close_idx].end_line,
                        end_col=code[close_idx].end_col,
                        body_hash=_hash_normalized(norm),
                    )
                )

    return ctes, subqueries


def _emit_duplicate_groups(
    blocks: Sequence[_SqlBlock],
    *,
    rule_id: str,
    default_severity: str,
    kind_label: str,
    config: PareConfig,
    directives: Mapping[str, FileDirectives],
) -> list[Diagnostic]:
    empty_dir = FileDirectives(directives=(), rule_overrides={})
    groups: dict[str, list[_SqlBlock]] = {}
    for blk in blocks:
        groups.setdefault(blk.body_hash, []).append(blk)

    diagnostics: list[Diagnostic] = []
    for body_hash in sorted(groups):
        members = sorted(groups[body_hash], key=lambda b: (b.rel_path, b.line, b.col))
        if len(members) < 2:
            continue
        first = members[0]
        for dup in members[1:]:
            fdir = directives.get(dup.rel_path, empty_dir)
            if kind_label == "CTE":
                msg = (
                    f"Duplicate CTE '{dup.name}' has identical structure to "
                    f"'{first.name}' in {first.rel_path}"
                )
                hint = "Extract the shared CTE into a reusable view or single CTE."
            else:
                msg = f"Duplicate subquery has identical structure to subquery in {first.rel_path}"
                hint = "Extract the repeated subquery into a shared CTE or view."
            diag = emit_diagnostic(
                rule_id=rule_id,
                default_severity=default_severity,
                rel_path=dup.rel_path,
                line=dup.line,
                col=dup.col,
                end_line=dup.end_line,
                end_col=dup.end_col,
                message=msg,
                fingerprint=make_fingerprint(f"{rule_id}:{dup.rel_path}:{dup.name}:{body_hash}"),
                hint=hint,
                config=config,
                file_directives=fdir,
            )
            if diag is not None:
                diagnostics.append(diag)
    return diagnostics


def check_dedup(
    file_tokens: Mapping[str, Sequence[Token]],
    config: PareConfig,
    directives: Mapping[str, FileDirectives],
) -> list[Diagnostic]:
    """Detect duplicate CTEs and non-trivial subqueries across SQL files."""
    all_ctes: list[_SqlBlock] = []
    all_subqueries: list[_SqlBlock] = []

    for rel_path in sorted(file_tokens):
        ctes, subqueries = _extract_blocks(rel_path, file_tokens[rel_path], config.dedup.min_tokens)
        all_ctes.extend(ctes)
        all_subqueries.extend(subqueries)

    diagnostics: list[Diagnostic] = []
    diagnostics.extend(
        _emit_duplicate_groups(
            all_ctes,
            rule_id=RULE_DUPLICATE_CTE,
            default_severity=config.dedup.duplicate_cte,
            kind_label="CTE",
            config=config,
            directives=directives,
        )
    )
    diagnostics.extend(
        _emit_duplicate_groups(
            all_subqueries,
            rule_id=RULE_DUPLICATE_SUBQUERY,
            default_severity=config.dedup.duplicate_subquery,
            kind_label="subquery",
            config=config,
            directives=directives,
        )
    )
    diagnostics.sort(key=lambda d: (d.file, d.line, d.col, d.rule_id, d.fingerprint))
    return diagnostics
