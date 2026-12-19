"""Configuration loading and deterministic SQL file discovery."""

from __future__ import annotations

import fnmatch
import os
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

JUNK_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".lake",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "target",
        "vendor",
        "venv",
    }
)

_VALID_SEVERITIES: frozenset[str] = frozenset({"error", "warn", "note", "off"})
_VALID_INLINE_CONFIG: frozenset[str] = frozenset({"allow", "warn", "forbid"})


@dataclass(frozen=True)
class GovernanceConfig:
    """Immutable [governance] lock settings."""

    inline_config: str = "allow"
    forbid_inline_suppressions: bool = False
    require_suppression_reason: bool = False


@dataclass(frozen=True)
class DagRulesConfig:
    """Configuration for dag/* rules."""

    import_cycle: str = "error"


@dataclass(frozen=True)
class DedupRulesConfig:
    """Configuration for dedup/* rules."""

    duplicate_cte: str = "warn"
    duplicate_subquery: str = "warn"
    min_tokens: int = 8


@dataclass(frozen=True)
class HygieneRulesConfig:
    """Configuration for hygiene/* rules."""

    tautological_check: str = "error"
    duplicate_case_branch: str = "warn"
    duplicate_union_branch: str = "warn"


@dataclass(frozen=True)
class PareConfig:
    """Resolved pare-sql configuration."""

    dialect: str = "ansi"
    exclude: tuple[str, ...] = ()
    governance: GovernanceConfig = GovernanceConfig()
    dag: DagRulesConfig = DagRulesConfig()
    dedup: DedupRulesConfig = DedupRulesConfig()
    hygiene: HygieneRulesConfig = HygieneRulesConfig()


def find_config_file(start: Path) -> Path | None:
    """Walk upward from start to VCS root, returning the first pare.toml found."""
    cur = start.resolve()
    if cur.is_file():
        cur = cur.parent
    while True:
        for name in ("pare.toml", ".pare.toml"):
            candidate = cur / name
            if candidate.is_file():
                return candidate
        if (cur / ".git").exists() or cur.parent == cur:
            return None
        cur = cur.parent


def _validate_choice(value: Any, allowed: frozenset[str], key: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"Invalid value for {key}: {value!r}")
    return value


def parse_config_dict(raw: dict[str, Any]) -> PareConfig:
    """Parse a raw TOML dict into a validated PareConfig."""
    project = raw.get("project", {})
    exclude_raw = project.get("exclude", [])
    if not isinstance(exclude_raw, list) or not all(isinstance(x, str) for x in exclude_raw):
        raise ValueError("Invalid [project].exclude: expected list of strings")

    gov_raw = raw.get("governance", {})
    inline_config = _validate_choice(
        gov_raw.get("inline_config", "allow"),
        _VALID_INLINE_CONFIG,
        "governance.inline_config",
    )
    governance = GovernanceConfig(
        inline_config=inline_config,
        forbid_inline_suppressions=bool(gov_raw.get("forbid_inline_suppressions", False)),
        require_suppression_reason=bool(gov_raw.get("require_suppression_reason", False)),
    )

    rules_dag = raw.get("rules", {}).get("dag", {})
    rules_dedup = raw.get("rules", {}).get("dedup", {})
    rules_hygiene = raw.get("rules", {}).get("hygiene", {})
    lang_sql = raw.get("languages", {}).get("sql", {})
    sql_rules = lang_sql.get("rules", {})
    sql_dag = sql_rules.get("dag", {})
    sql_dedup = sql_rules.get("dedup", {})
    sql_hygiene = sql_rules.get("hygiene", {})

    import_cycle = _validate_choice(
        sql_dag.get("import-cycle", rules_dag.get("import-cycle", "error")),
        _VALID_SEVERITIES,
        "rules.dag.import-cycle",
    )
    duplicate_cte = _validate_choice(
        sql_dedup.get("duplicate-cte", rules_dedup.get("duplicate-cte", "warn")),
        _VALID_SEVERITIES,
        "rules.dedup.duplicate-cte",
    )
    duplicate_subquery = _validate_choice(
        sql_dedup.get("duplicate-subquery", rules_dedup.get("duplicate-subquery", "warn")),
        _VALID_SEVERITIES,
        "rules.dedup.duplicate-subquery",
    )
    min_tokens_raw = sql_dedup.get("min_tokens", rules_dedup.get("min_tokens", 8))
    if (
        not isinstance(min_tokens_raw, int)
        or isinstance(min_tokens_raw, bool)
        or min_tokens_raw < 1
    ):
        raise ValueError(f"Invalid rules.dedup.min_tokens: {min_tokens_raw!r}")

    tautological_check = _validate_choice(
        sql_hygiene.get("tautological-check", rules_hygiene.get("tautological-check", "error")),
        _VALID_SEVERITIES,
        "rules.hygiene.tautological-check",
    )
    duplicate_case_branch = _validate_choice(
        sql_hygiene.get(
            "duplicate-case-branch",
            rules_hygiene.get("duplicate-case-branch", "warn"),
        ),
        _VALID_SEVERITIES,
        "rules.hygiene.duplicate-case-branch",
    )
    duplicate_union_branch = _validate_choice(
        sql_hygiene.get(
            "duplicate-union-branch",
            rules_hygiene.get("duplicate-union-branch", "warn"),
        ),
        _VALID_SEVERITIES,
        "rules.hygiene.duplicate-union-branch",
    )

    dialect = lang_sql.get("dialect", "ansi")
    if not isinstance(dialect, str) or not dialect:
        raise ValueError(f"Invalid [languages.sql].dialect: {dialect!r}")

    return PareConfig(
        dialect=dialect,
        exclude=tuple(exclude_raw),
        governance=governance,
        dag=DagRulesConfig(import_cycle=import_cycle),
        dedup=DedupRulesConfig(
            duplicate_cte=duplicate_cte,
            duplicate_subquery=duplicate_subquery,
            min_tokens=min_tokens_raw,
        ),
        hygiene=HygieneRulesConfig(
            tautological_check=tautological_check,
            duplicate_case_branch=duplicate_case_branch,
            duplicate_union_branch=duplicate_union_branch,
        ),
    )


def load_config(start: Path, config_path: Path | None = None) -> PareConfig:
    """Load pare-sql configuration from explicit path, discovered pare.toml, or defaults."""
    target = config_path if config_path is not None else find_config_file(start)
    if target is None:
        return PareConfig()
    try:
        raw = tomllib.loads(target.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Failed to load config {target}: {exc}") from exc
    return parse_config_dict(raw)


def _is_excluded(rel_posix: str, exclude: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(rel_posix, pat) for pat in exclude)


def discover_sql_files(
    paths: Sequence[Path],
    exclude: Sequence[str] = (),
) -> list[Path]:
    """Discover .sql files deterministically while pruning junk directories."""
    found: set[Path] = set()
    for raw_path in paths:
        path = raw_path.resolve()
        if path.is_file():
            if path.suffix.lower() == ".sql":
                found.add(path)
            continue
        if not path.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = sorted(d for d in dirnames if d not in JUNK_DIRS)
            base = Path(dirpath)
            for fname in sorted(filenames):
                if not fname.lower().endswith(".sql"):
                    continue
                candidate = base / fname
                rel = candidate.relative_to(path).as_posix()
                if not _is_excluded(rel, exclude):
                    found.add(candidate)
    return sorted(found)
