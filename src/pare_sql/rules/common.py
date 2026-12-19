"""Shared diagnostic model and emission helpers for pare-sql rules."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from pare_sql.config import PareConfig
from pare_sql.directives import FileDirectives, match_suppression, resolve_diagnostic_tier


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


def make_fingerprint(key: str) -> str:
    """Return a canonical sha256:<64hex> fingerprint for a structural key."""
    return f"sha256:{hashlib.sha256(key.encode('utf-8')).hexdigest()}"


def effective_severity(
    rule_id: str,
    default_severity: str,
    config: PareConfig,
    file_directives: FileDirectives,
) -> str:
    """Resolve effective base severity, honoring inline metadata when allowed."""
    if config.governance.inline_config != "forbid":
        override = file_directives.rule_overrides.get(rule_id)
        if override in {"error", "warn", "note", "off"}:
            return override
    return default_severity


def emit_diagnostic(
    *,
    rule_id: str,
    default_severity: str,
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
    """Build a Diagnostic after applying severity overrides and inline suppressions."""
    base_sev = effective_severity(rule_id, default_severity, config, file_directives)
    if base_sev == "off":
        return None
    suppression = match_suppression(rule_id, line, file_directives)
    severity, strength, suppressed, reason = resolve_diagnostic_tier(
        base_sev,
        suppression,
        config.governance,
    )
    return Diagnostic(
        rule_id=rule_id,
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
