"""Smoke tests for the pare-sql CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pare_sql import SPEC_REF, __version__, cli


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify --version prints the package version and exits 0."""
    code = cli.main(["--version"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == f"pare-sql {__version__}"


def test_check_json_envelope(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify check --format json emits a valid pare-report v0.1 envelope."""
    code = cli.main(["check", "--format", "json"])
    captured = capsys.readouterr()
    assert code == 0

    payload = json.loads(captured.out)
    assert payload["schema_version"] == "0.1"
    assert payload["tool"] == "pare-sql"
    assert payload["tool_version"] == __version__
    assert payload["spec_ref"] == SPEC_REF
    assert payload["summary"] == {
        "errors": 0,
        "strong_warnings": 0,
        "weak_warnings": 0,
        "suppressed_unreasoned": 0,
        "suppressed_reasoned": 0,
    }
    assert payload["diagnostics"] == []


def test_check_text_output(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify default text output and --fail-on-warn exit cleanly."""
    code = cli.main(["check", "--fail-on-warn"])
    captured = capsys.readouterr()
    assert code == 0
    assert "0 errors, 0 strong warnings, 0 weak warnings" in captured.out


def test_unknown_flag_exits_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify unknown CLI flags return exit code 2."""
    code = cli.main(["--nonexistent-flag"])
    captured = capsys.readouterr()
    assert code == 2
    assert "unrecognized arguments" in captured.err


def test_non_int_system_exit_returns_two(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify non-integer SystemExit codes map to exit code 2."""

    def raise_str_exit(_self: object, _argv: object = None) -> None:
        raise SystemExit("fatal")

    monkeypatch.setattr(cli.argparse.ArgumentParser, "parse_args", raise_str_exit)
    assert cli.main([]) == 2


def test_no_subcommand_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify invoking pare-sql without a subcommand prints help and exits 0."""
    code = cli.main([])
    captured = capsys.readouterr()
    assert code == 0
    assert "usage: pare-sql" in captured.out


def test_skill_install_dry_run_install_and_skip(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify skill install supports dry-run, atomic install, and skip-if-unchanged."""
    dest = tmp_path / "skills" / "pare-sql" / "SKILL.md"

    assert cli.main(["skill", "install", "--dest", str(dest), "--dry-run"]) == 0
    assert "would install:" in capsys.readouterr().out
    assert not dest.exists()

    assert cli.main(["skill", "install", "--dest", str(dest)]) == 0
    assert "installed:" in capsys.readouterr().out
    assert dest.is_file()
    assert "pare-sql" in dest.read_text(encoding="utf-8")

    assert cli.main(["skill", "install", "--dest", str(dest)]) == 0
    assert "unchanged:" in capsys.readouterr().out


def test_load_bundled_skill_prefers_package_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify load_bundled_skill reads the wheel-bundled copy when present."""
    fake_pkg = tmp_path / "pare_sql"
    skill_file = fake_pkg / "skills" / "pare-sql" / "SKILL.md"
    skill_file.parent.mkdir(parents=True)
    skill_file.write_text("# bundled skill\n", encoding="utf-8")

    monkeypatch.setattr(cli, "__file__", str(fake_pkg / "cli.py"))
    assert cli.load_bundled_skill() == "# bundled skill\n"
