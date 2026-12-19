"""Static SQL hygiene rules: tautologies, CASE WHEN branches, and UNION duplicates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pare_sql.config import PareConfig
from pare_sql.directives import FileDirectives
from pare_sql.lexer import Token
from pare_sql.rules.common import Diagnostic, emit_diagnostic, make_fingerprint
from pare_sql.rules.dedup import normalize_tokens

RULE_TAUTOLOGICAL_CHECK = "hygiene/tautological-check"
RULE_DUPLICATE_CASE_BRANCH = "hygiene/duplicate-case-branch"
RULE_DUPLICATE_UNION_BRANCH = "hygiene/duplicate-union-branch"

_PREDICATE_INTRODUCERS: frozenset[str] = frozenset({"WHERE", "HAVING", "WHEN", "AND", "OR"})
_CMP_OPS: frozenset[str] = frozenset({"=", "<>", "!="})
_VALUE_KINDS: frozenset[str] = frozenset({"IDENT", "NUMBER", "STRING"})


def _is_kw(tok: Token, word: str) -> bool:
    return tok.kind == "KEYWORD" and tok.text.upper() == word


def _is_always_true_cond(norm: tuple[str, ...]) -> bool:
    if norm == ("TRUE",):
        return True
    return len(norm) == 3 and norm[1] == "=" and norm[0] == norm[2]


def _check_tautologies(
    rel_path: str,
    code: Sequence[Token],
    config: PareConfig,
    fdir: FileDirectives,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    n = len(code)
    for i, tok in enumerate(code):
        if tok.kind != "KEYWORD" or tok.text.upper() not in _PREDICATE_INTRODUCERS:
            continue
        if i + 1 >= n:
            continue
        nxt = code[i + 1]
        if nxt.kind == "KEYWORD" and nxt.text.upper() in {"TRUE", "FALSE"}:
            val = nxt.text.upper()
            diag = emit_diagnostic(
                rule_id=RULE_TAUTOLOGICAL_CHECK,
                default_severity=config.hygiene.tautological_check,
                rel_path=rel_path,
                line=nxt.line,
                col=nxt.col,
                end_line=nxt.end_line,
                end_col=nxt.end_col,
                message=f"Tautological predicate: always-{val.lower()} literal '{val}'",
                fingerprint=make_fingerprint(f"{RULE_TAUTOLOGICAL_CHECK}:{rel_path}:lit:{val}"),
                hint="Remove the constant predicate or replace it with a meaningful condition.",
                config=config,
                file_directives=fdir,
            )
            if diag is not None:
                diagnostics.append(diag)
            continue

        if (
            i + 3 < n
            and code[i + 2].text in _CMP_OPS
            and nxt.kind in _VALUE_KINDS
            and code[i + 3].kind == nxt.kind
        ):
            lhs = normalize_tokens([nxt])[0]
            rhs = normalize_tokens([code[i + 3]])[0]
            if lhs == rhs:
                op = code[i + 2].text
                diag = emit_diagnostic(
                    rule_id=RULE_TAUTOLOGICAL_CHECK,
                    default_severity=config.hygiene.tautological_check,
                    rel_path=rel_path,
                    line=nxt.line,
                    col=nxt.col,
                    end_line=code[i + 3].end_line,
                    end_col=code[i + 3].end_col,
                    message=f"Tautological predicate: '{nxt.text} {op} {code[i + 3].text}'",
                    fingerprint=make_fingerprint(
                        f"{RULE_TAUTOLOGICAL_CHECK}:{rel_path}:cmp:{lhs}{op}{rhs}"
                    ),
                    hint=(
                        "Replace the self/constant comparison with a real column "
                        "or parameter check."
                    ),
                    config=config,
                    file_directives=fdir,
                )
                if diag is not None:
                    diagnostics.append(diag)
    return diagnostics


def _check_case_blocks(
    rel_path: str,
    code: Sequence[Token],
    config: PareConfig,
    fdir: FileDirectives,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    n = len(code)
    for i, tok in enumerate(code):
        if not _is_kw(tok, "CASE"):
            continue
        depth = 0
        seen_conds: set[tuple[str, ...]] = set()
        always_true_seen = False
        j = i + 1
        while j < n:
            cur = code[j]
            if _is_kw(cur, "CASE"):
                depth += 1
            elif _is_kw(cur, "END"):
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and _is_kw(cur, "WHEN"):
                cond_start = j + 1
                k = cond_start
                sub_depth = 0
                while k < n:
                    if _is_kw(code[k], "CASE"):
                        sub_depth += 1
                    elif _is_kw(code[k], "END") and sub_depth > 0:
                        sub_depth -= 1
                    elif sub_depth == 0 and _is_kw(code[k], "THEN"):
                        break
                    k += 1
                norm_cond = normalize_tokens(code[cond_start:k])
                if always_true_seen:
                    diag = emit_diagnostic(
                        rule_id=RULE_DUPLICATE_CASE_BRANCH,
                        default_severity=config.hygiene.duplicate_case_branch,
                        rel_path=rel_path,
                        line=cur.line,
                        col=cur.col,
                        end_line=cur.end_line,
                        end_col=cur.end_col,
                        message="Unreachable CASE WHEN branch after always-true condition",
                        fingerprint=make_fingerprint(
                            f"{RULE_DUPLICATE_CASE_BRANCH}:{rel_path}:unreachable:"
                            f"{' '.join(norm_cond)}"
                        ),
                        hint="Remove the unreachable WHEN branch or fix the preceding condition.",
                        config=config,
                        file_directives=fdir,
                    )
                    if diag is not None:
                        diagnostics.append(diag)
                elif norm_cond in seen_conds:
                    diag = emit_diagnostic(
                        rule_id=RULE_DUPLICATE_CASE_BRANCH,
                        default_severity=config.hygiene.duplicate_case_branch,
                        rel_path=rel_path,
                        line=cur.line,
                        col=cur.col,
                        end_line=cur.end_line,
                        end_col=cur.end_col,
                        message=f"Duplicate CASE WHEN condition: {' '.join(norm_cond)}",
                        fingerprint=make_fingerprint(
                            f"{RULE_DUPLICATE_CASE_BRANCH}:{rel_path}:dup:{' '.join(norm_cond)}"
                        ),
                        hint="Remove or consolidate the duplicate WHEN branch.",
                        config=config,
                        file_directives=fdir,
                    )
                    if diag is not None:
                        diagnostics.append(diag)
                else:
                    seen_conds.add(norm_cond)
                    if _is_always_true_cond(norm_cond):
                        always_true_seen = True
                j = k
            elif depth == 0 and _is_kw(cur, "ELSE") and always_true_seen:
                diag = emit_diagnostic(
                    rule_id=RULE_DUPLICATE_CASE_BRANCH,
                    default_severity=config.hygiene.duplicate_case_branch,
                    rel_path=rel_path,
                    line=cur.line,
                    col=cur.col,
                    end_line=cur.end_line,
                    end_col=cur.end_col,
                    message="Unreachable CASE ELSE branch after always-true WHEN condition",
                    fingerprint=make_fingerprint(
                        f"{RULE_DUPLICATE_CASE_BRANCH}:{rel_path}:unreachable-else"
                    ),
                    hint="Remove the unreachable ELSE branch or fix the preceding WHEN condition.",
                    config=config,
                    file_directives=fdir,
                )
                if diag is not None:
                    diagnostics.append(diag)
            j += 1
    return diagnostics


def _check_union_branches(
    rel_path: str,
    code: Sequence[Token],
    config: PareConfig,
    fdir: FileDirectives,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    # Split into top-level statements on ';'
    statements: list[list[Token]] = []
    cur_stmt: list[Token] = []
    depth = 0
    for tok in code:
        if tok.text == "(":
            depth += 1
        elif tok.text == ")" and depth > 0:
            depth -= 1
        if tok.text == ";" and depth == 0:
            if cur_stmt:
                statements.append(cur_stmt)
                cur_stmt = []
            continue
        cur_stmt.append(tok)
    if cur_stmt:
        statements.append(cur_stmt)

    for stmt in statements:
        branches: list[list[Token]] = []
        current: list[Token] = []
        b_depth = 0
        i = 0
        while i < len(stmt):
            tok = stmt[i]
            if tok.text == "(":
                b_depth += 1
            elif tok.text == ")" and b_depth > 0:
                b_depth -= 1
            if b_depth == 0 and _is_kw(tok, "UNION"):
                branches.append(current)
                current = []
                i += 1
                if i < len(stmt) and (_is_kw(stmt[i], "ALL") or _is_kw(stmt[i], "DISTINCT")):
                    i += 1
                continue
            current.append(tok)
            i += 1
        branches.append(current)

        if len(branches) < 2:
            continue

        seen: set[tuple[str, ...]] = set()
        for branch in branches:
            if not branch:
                continue
            norm = normalize_tokens(branch)
            if norm in seen:
                first_tok = branch[0]
                last_tok = branch[-1]
                diag = emit_diagnostic(
                    rule_id=RULE_DUPLICATE_UNION_BRANCH,
                    default_severity=config.hygiene.duplicate_union_branch,
                    rel_path=rel_path,
                    line=first_tok.line,
                    col=first_tok.col,
                    end_line=last_tok.end_line,
                    end_col=last_tok.end_col,
                    message="Duplicate UNION branch with identical query structure",
                    fingerprint=make_fingerprint(
                        f"{RULE_DUPLICATE_UNION_BRANCH}:{rel_path}:{' '.join(norm)}"
                    ),
                    hint="Remove the duplicate UNION branch.",
                    config=config,
                    file_directives=fdir,
                )
                if diag is not None:
                    diagnostics.append(diag)
            else:
                seen.add(norm)
    return diagnostics


def check_hygiene(
    file_tokens: Mapping[str, Sequence[Token]],
    config: PareConfig,
    directives: Mapping[str, FileDirectives],
) -> list[Diagnostic]:
    """Run static SQL hygiene rules across all discovered files."""
    empty_dir = FileDirectives(directives=(), rule_overrides={})
    diagnostics: list[Diagnostic] = []

    for rel_path in sorted(file_tokens):
        code = [t for t in file_tokens[rel_path] if t.kind != "COMMENT"]
        fdir = directives.get(rel_path, empty_dir)
        diagnostics.extend(_check_tautologies(rel_path, code, config, fdir))
        diagnostics.extend(_check_case_blocks(rel_path, code, config, fdir))
        diagnostics.extend(_check_union_branches(rel_path, code, config, fdir))

    diagnostics.sort(key=lambda d: (d.file, d.line, d.col, d.rule_id, d.fingerprint))
    return diagnostics
