"""Command-line interface for pare-sql."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pare_sql import SPEC_REF, __version__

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


def run_check(output_format: str) -> int:
    """Run the Batch 0 check command and emit the canonical report."""
    report: dict[str, object] = {
        "schema_version": "0.1",
        "tool": "pare-sql",
        "tool_version": __version__,
        "spec_ref": SPEC_REF,
        "summary": {
            "errors": 0,
            "strong_warnings": 0,
            "weak_warnings": 0,
            "suppressed_unreasoned": 0,
            "suppressed_reasoned": 0,
        },
        "diagnostics": [],
    }
    if output_format == "json":
        print(json.dumps(report, indent=2))
    else:
        print("pare-sql: 0 errors, 0 strong warnings, 0 weak warnings")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for pare-sql."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if args.command == "check":
        return run_check(args.format)
    if args.command == "skill" and args.skill_command == "install":
        print(install_skill(args.dest, dry_run=args.dry_run))
        return 0

    parser.print_help()
    return 0
