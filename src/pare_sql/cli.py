"""Command-line interface for pare-sql."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pare_sql import SPEC_REF, __version__
from pare_sql.config import discover_sql_files, load_config
from pare_sql.directives import FileDirectives, parse_directives
from pare_sql.lexer import Token, tokenize
from pare_sql.parser import ParsedFile, parse_sql
from pare_sql.rules import Diagnostic, check_dag_cycles, check_dedup, check_hygiene

DEFAULT_SKILL_DEST = Path.home() / ".gemini" / "config" / "skills" / "pare-sql" / "SKILL.md"


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="pare-sql",
        description="Deterministic, zero-config structural hygiene for SQL.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pare-sql {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    check_parser = subparsers.add_parser("check", help="Run structural hygiene checks on SQL.")
    check_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    check_parser.add_argument(
        "--fail-on-warn",
        action="store_true",
        help="Exit with code 1 when strong warnings are present.",
    )
    check_parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Explicit path to pare.toml configuration file.",
    )
    check_parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Target files or directories to check.",
    )

    skill_parser = subparsers.add_parser("skill", help="Manage the bundled agent skill.")
    skill_subparsers = skill_parser.add_subparsers(dest="skill_command")
    install_parser = skill_subparsers.add_parser(
        "install",
        help="Install the bundled pare-sql SKILL.md.",
    )
    install_parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_SKILL_DEST,
        help="Destination path for SKILL.md.",
    )
    install_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be written without modifying the filesystem.",
    )

    return parser


def load_bundled_skill() -> str:
    """Load the bundled SKILL.md content from the installed package or repo root."""
    pkg_skill = Path(__file__).resolve().parent / "skills" / "pare-sql" / "SKILL.md"
    if pkg_skill.is_file():
        return pkg_skill.read_text(encoding="utf-8")
    repo_skill = Path(__file__).resolve().parents[2] / "skills" / "pare-sql" / "SKILL.md"
    return repo_skill.read_text(encoding="utf-8")


def install_skill(dest: Path, *, dry_run: bool = False) -> str:
    """Install SKILL.md atomically, skipping writes when content is unchanged."""
    content = load_bundled_skill()
    if dest.is_file() and dest.read_text(encoding="utf-8") == content:
        return f"unchanged: {dest}"
    if dry_run:
        return f"would install: {dest}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dest.parent, prefix=".SKILL.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.replace(tmp_path, dest)
    return f"installed: {dest}"


def _relative_posix(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def _summarize(diagnostics: Sequence[Diagnostic]) -> dict[str, int]:
    return {
        "errors": sum(1 for d in diagnostics if d.severity == "error"),
        "strong_warnings": sum(1 for d in diagnostics if d.severity == "warning"),
        "weak_warnings": sum(1 for d in diagnostics if d.severity == "note"),
        "suppressed_unreasoned": sum(
            1 for d in diagnostics if d.suppressed and d.suppression_reason is None
        ),
        "suppressed_reasoned": sum(
            1 for d in diagnostics if d.suppressed and d.suppression_reason is not None
        ),
    }


def _format_text(diagnostics: Sequence[Diagnostic], summary: dict[str, int]) -> str:
    lines: list[str] = []
    label_map = {"error": "error", "warning": "warn", "note": "note"}
    for d in diagnostics:
        tier = label_map[d.severity]
        lines.append(f"{d.file}:{d.line}:{d.col}: {tier} [{d.rule_id}] {d.message}")
    lines.append(
        f"pare-sql: {summary['errors']} errors, "
        f"{summary['strong_warnings']} strong warnings, "
        f"{summary['weak_warnings']} weak warnings"
    )
    return "\n".join(lines)


def run_check(
    paths: Sequence[str],
    output_format: str,
    *,
    fail_on_warn: bool = False,
    config_path: Path | None = None,
) -> int:
    """Run structural hygiene checks on SQL targets and emit the canonical report."""
    target_paths = [Path(p) for p in paths]
    base_dir = target_paths[0].resolve()
    if base_dir.is_file():
        base_dir = base_dir.parent

    try:
        config = load_config(base_dir, config_path=config_path)
    except ValueError as exc:
        print(f"pare-sql: config error: {exc}", file=sys.stderr)
        return 2

    sql_files = discover_sql_files(target_paths, exclude=config.exclude)
    parsed_files: dict[str, ParsedFile] = {}
    file_tokens: dict[str, list[Token]] = {}
    file_directives: dict[str, FileDirectives] = {}

    for sql_path in sql_files:
        rel = _relative_posix(sql_path, base_dir)
        source = sql_path.read_text(encoding="utf-8")
        tokens = tokenize(source)
        file_tokens[rel] = tokens
        file_directives[rel] = parse_directives(tokens)
        parsed_files[rel] = parse_sql(source, dialect=config.dialect)

    diagnostics = [
        *check_dag_cycles(parsed_files, config, file_directives),
        *check_dedup(file_tokens, config, file_directives),
        *check_hygiene(file_tokens, config, file_directives),
    ]
    diagnostics.sort(key=lambda d: (d.file, d.line, d.col, d.rule_id, d.fingerprint))
    summary = _summarize(diagnostics)

    report: dict[str, object] = {
        "schema_version": "0.1",
        "tool": "pare-sql",
        "tool_version": __version__,
        "spec_ref": SPEC_REF,
        "summary": summary,
        "diagnostics": [d.to_dict() for d in diagnostics],
    }
    if output_format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(_format_text(diagnostics, summary))

    if summary["errors"] > 0 or (fail_on_warn and summary["strong_warnings"] > 0):
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for pare-sql."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if args.command == "check":
        return run_check(
            args.paths,
            args.format,
            fail_on_warn=args.fail_on_warn,
            config_path=args.config,
        )
    if args.command == "skill" and args.skill_command == "install":
        print(install_skill(args.dest, dry_run=args.dry_run))
        return 0

    parser.print_help()
    return 0
