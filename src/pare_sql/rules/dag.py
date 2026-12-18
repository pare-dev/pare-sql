"""DAG dependency cycle detection (dag/import-cycle) for SQL views and CTEs."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pare_sql.config import PareConfig
from pare_sql.directives import FileDirectives, match_suppression, resolve_diagnostic_tier
from pare_sql.parser import CteDef, ParsedFile, ViewDef

RULE_IMPORT_CYCLE = "dag/import-cycle"


@dataclass(frozen=True)
class Diagnostic:
    """A single pare diagnostic matching pare-report.schema.json."""

    rule_id: str
    severity: str
    strength: str
    suppressed: bool
    suppression_reason: str | None
    file: str
    line: int
    col: int
    end_line: int | None
    end_col: int | None
    message: str
    fingerprint: str
    hint: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize diagnostic to canonical JSON envelope dict."""
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "strength": self.strength,
            "suppressed": self.suppressed,
            "suppression_reason": self.suppression_reason,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "end_line": self.end_line,
            "end_col": self.end_col,
            "message": self.message,
            "fingerprint": self.fingerprint,
            "hint": self.hint,
        }


def _tarjan_cycles(graph: Mapping[str, Sequence[str]]) -> list[list[str]]:
    """Return all cyclic strongly connected components in deterministic order."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in sorted(graph.get(node, ())):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                scc.append(member)
                if member == node:
                    break
            scc.sort()
            if len(scc) > 1 or scc[0] in graph.get(scc[0], ()):
                cycles.append(scc)

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)

    cycles.sort()
    return cycles


def _make_fingerprint(key: str) -> str:
    return f"sha256:{hashlib.sha256(key.encode('utf-8')).hexdigest()}"


def _effective_severity(
    config: PareConfig,
    file_directives: FileDirectives,
) -> str:
    if config.governance.inline_config != "forbid":
        override = file_directives.rule_overrides.get(RULE_IMPORT_CYCLE)
        if override in {"error", "warn", "note", "off"}:
            return override
    return config.dag.import_cycle


def _emit_cycle_diagnostic(
    *,
    rel_path: str,
    line: int,
    col: int,
    end_line: int,
    end_col: int,
    message: str,
    fingerprint: str,
    hint: str,
    config: PareConfig,
    file_directives: FileDirectives,
) -> Diagnostic | None:
    base_sev = _effective_severity(config, file_directives)
    if base_sev == "off":
        return None
    suppression = match_suppression(RULE_IMPORT_CYCLE, line, file_directives)
    severity, strength, suppressed, reason = resolve_diagnostic_tier(
        base_sev,
        suppression,
        config.governance,
    )
    return Diagnostic(
        rule_id=RULE_IMPORT_CYCLE,
        severity=severity,
        strength=strength,
        suppressed=suppressed,
        suppression_reason=reason,
        file=rel_path,
        line=line,
        col=col,
        end_line=end_line,
        end_col=end_col,
        message=message,
        fingerprint=fingerprint,
        hint=hint,
    )


def _check_cte_scope(
    rel_path: str,
    ctes: Sequence[CteDef],
    config: PareConfig,
    file_directives: FileDirectives,
) -> list[Diagnostic]:
    cte_map: dict[str, CteDef] = {c.name: c for c in ctes}
    graph: dict[str, list[str]] = {}
    for cte in ctes:
        edges = [
            ref
            for ref in cte.refs
            if ref in cte_map and not (cte.recursive and ref == cte.name)
        ]
        graph[cte.name] = edges

    diagnostics: list[Diagnostic] = []
    for scc in _tarjan_cycles(graph):
        anchor = cte_map[scc[0]]
        chain = " -> ".join([*scc, scc[0]])
        diag = _emit_cycle_diagnostic(
            rel_path=rel_path,
            line=anchor.line,
            col=anchor.col,
            end_line=anchor.end_line,
            end_col=anchor.end_col,
            message=f"CTE dependency cycle detected: {chain}",
            fingerprint=_make_fingerprint(f"{RULE_IMPORT_CYCLE}:cte:{rel_path}:{':'.join(scc)}"),
            hint="Break the circular CTE reference or use WITH RECURSIVE for valid self-recursion.",
            config=config,
            file_directives=file_directives,
        )
        if diag is not None:
            diagnostics.append(diag)
    return diagnostics


def check_dag_cycles(
    parsed_files: Mapping[str, ParsedFile],
    config: PareConfig,
    directives: Mapping[str, FileDirectives],
) -> list[Diagnostic]:
    """Detect cross-file view cycles and intra-query CTE cycles."""
    empty_directives = FileDirectives(directives=(), rule_overrides={})
    view_defs: dict[str, tuple[str, ViewDef]] = {}
    diagnostics: list[Diagnostic] = []

    for rel_path in sorted(parsed_files):
        parsed = parsed_files[rel_path]
        fdir = directives.get(rel_path, empty_directives)
        for view in parsed.views:
            view_defs.setdefault(view.name, (rel_path, view))
            if view.ctes:
                diagnostics.extend(_check_cte_scope(rel_path, view.ctes, config, fdir))
        if parsed.standalone_ctes:
            diagnostics.extend(_check_cte_scope(rel_path, parsed.standalone_ctes, config, fdir))

    view_graph: dict[str, list[str]] = {
        name: [ref for ref in view.refs if ref in view_defs]
        for name, (_, view) in view_defs.items()
    }
    for scc in _tarjan_cycles(view_graph):
        rel_path, anchor = view_defs[scc[0]]
        fdir = directives.get(rel_path, empty_directives)
        chain = " -> ".join([*scc, scc[0]])
        diag = _emit_cycle_diagnostic(
            rel_path=rel_path,
            line=anchor.line,
            col=anchor.col,
            end_line=anchor.end_line,
            end_col=anchor.end_col,
            message=f"View dependency cycle detected: {chain}",
            fingerprint=_make_fingerprint(f"{RULE_IMPORT_CYCLE}:view:{':'.join(scc)}"),
            hint="Break the circular view reference by extracting a shared base view or table.",
            config=config,
            file_directives=fdir,
        )
        if diag is not None:
            diagnostics.append(diag)

    diagnostics.sort(key=lambda d: (d.file, d.line, d.col, d.rule_id, d.fingerprint))
    return diagnostics
