"""Inline directive and file metadata block parser for SQL."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pare_sql.config import GovernanceConfig
from pare_sql.lexer import Token

_DIRECTIVE_RE = re.compile(
    r"^--\s*pare:\s+"
    r"(?P<action>ignore-next-line|ignore|disable|enable|file-ignore)\s+"
    r"(?P<rules>[a-z][a-z0-9]*/(?:[a-z][a-z0-9-]*|\*)(?:\s*,\s*[a-z][a-z0-9]*/(?:[a-z][a-z0-9-]*|\*))*)"
    r"(?:\s+--(?:\s+(?P<reason>.*))?)?$"
)


@dataclass(frozen=True)
class Directive:
    """A parsed inline `-- pare:` directive."""

    action: str
    rules: tuple[str, ...]
    reason: str | None
    line: int


@dataclass(frozen=True)
class FileDirectives:
    """All inline directives and non-governance metadata overrides for a file."""

    directives: tuple[Directive, ...]
    rule_overrides: dict[str, str]


def _rule_matches(rule_id: str, pattern: str) -> bool:
    if pattern.endswith("/*"):
        return rule_id.startswith(pattern[:-1])
    return rule_id == pattern


def _parse_metadata_toml(lines: list[str]) -> dict[str, str]:
    """Parse non-governance rule overrides from a `-- /// pare` TOML block."""
    body = "\n".join(lines)
    try:
        raw: dict[str, Any] = tomllib.loads(body)
    except tomllib.TOMLDecodeError:
        return {}
    # Governance locks are strictly immutable and ignored from inline metadata blocks.
    overrides: dict[str, str] = {}
    rules = raw.get("rules", {})
    if isinstance(rules, dict):
        for ns, entries in rules.items():
            if isinstance(entries, dict):
                for slug, sev in entries.items():
                    if isinstance(sev, str):
                        overrides[f"{ns}/{slug}"] = sev
    return overrides


def parse_directives(tokens: Sequence[Token]) -> FileDirectives:
    """Extract inline `-- pare:` directives and `-- /// pare` blocks from tokens."""
    directives: list[Directive] = []
    rule_overrides: dict[str, str] = {}
    in_meta = False
    meta_lines: list[str] = []

    for tok in tokens:
        if tok.kind != "COMMENT" or not tok.text.startswith("--"):
            continue
        stripped = tok.text.strip()
        if not in_meta and stripped == "-- /// pare":
            in_meta = True
            meta_lines = []
            continue
        if in_meta:
            if stripped == "-- ///":
                rule_overrides.update(_parse_metadata_toml(meta_lines))
                in_meta = False
                meta_lines = []
            else:
                meta_lines.append(tok.text[2:].lstrip())
            continue

        match = _DIRECTIVE_RE.match(stripped)
        if match is None:
            continue
        rules = tuple(r.strip() for r in match.group("rules").split(","))
        raw_reason = match.group("reason")
        reason = raw_reason.strip() if raw_reason is not None and raw_reason.strip() else None
        directives.append(
            Directive(
                action=match.group("action"),
                rules=rules,
                reason=reason,
                line=tok.line,
            )
        )

    return FileDirectives(directives=tuple(directives), rule_overrides=rule_overrides)


def match_suppression(
    rule_id: str,
    line: int,
    file_directives: FileDirectives,
) -> Directive | None:
    """Return the active suppression directive for (rule_id, line), if any."""
    active_disable: Directive | None = None
    for d in file_directives.directives:
        if not any(_rule_matches(rule_id, pat) for pat in d.rules):
            continue
        if d.action == "file-ignore":
            return d
        if d.action == "ignore" and d.line == line:
            return d
        if d.action == "ignore-next-line" and d.line == line - 1:
            return d
        if d.action == "disable" and d.line <= line:
            active_disable = d
        elif d.action == "enable" and d.line <= line:
            active_disable = None
    return active_disable


def resolve_diagnostic_tier(
    base_severity: str,
    suppression: Directive | None,
    governance: GovernanceConfig,
) -> tuple[str, str, bool, str | None]:
    """Resolve (severity, strength, suppressed, suppression_reason) per spec."""
    if suppression is not None:
        if governance.forbid_inline_suppressions:
            return ("error", "hard", False, None)
        if suppression.reason is None:
            if governance.require_suppression_reason:
                return ("error", "hard", True, None)
            return ("warning", "strong", True, None)
        return ("note", "weak", True, suppression.reason)

    if base_severity == "warn":
        return ("warning", "strong", False, None)
    if base_severity == "note":
        return ("note", "weak", False, None)
    return ("error", "hard", False, None)
