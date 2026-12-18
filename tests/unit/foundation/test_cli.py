"""S00-AC-14: lazy CLI dispatch and exit codes (A12)."""

import sys
import types
from pathlib import Path

import pytest

from relay_sourcing import cli


def test_s00_ac14_dispatch_table() -> None:
    expected = {
        "demo": ("relay_sourcing.bootstrap.demo", "P00"),
        "db": ("relay_sourcing.bootstrap.db", "P00"),
        "synth": ("relay_sourcing.bootstrap.synth", "P02"),
        "train": ("relay_sourcing.bootstrap.train", "P02"),
        "serve-slack": ("relay_sourcing.bootstrap.slack", "P04"),
        "decide": ("relay_sourcing.bootstrap.decide", "P04"),
        "expire": ("relay_sourcing.bootstrap.expire", "P04"),
        "run": ("relay_sourcing.bootstrap.run", "P05"),
        "schedule": ("relay_sourcing.bootstrap.schedule", "P05"),
        "kill": ("relay_sourcing.bootstrap.kill", "P05"),
        "ops-report": ("relay_sourcing.bootstrap.ops_report", "P05"),
        "eval": ("relay_sourcing.bootstrap.eval", "P06"),
        "refit": ("relay_sourcing.bootstrap.refit", "P06"),
        "sales": ("relay_sourcing.bootstrap.sales", "P06"),
    }
    assert expected == cli.DISPATCH
    captured: list[list[str]] = []
    module = types.ModuleType("fake_demo_module")
    module.main = lambda argv: (captured.append(list(argv)), 7)[1]  # type: ignore[attr-defined]
    sys.modules["fake_demo_module"] = module
    try:
        original = cli.DISPATCH["demo"]
        cli.DISPATCH["demo"] = ("fake_demo_module", "P00")
        try:
            assert cli.main(["demo", "--approve-all", "--x=1", "positional"]) == 7
        finally:
            cli.DISPATCH["demo"] = original
    finally:
        del sys.modules["fake_demo_module"]
    assert captured == [["--approve-all", "--x=1", "positional"]]  # the tail, unparsed


def test_s00_ac14_missing_module_exit_4(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(cli.DISPATCH, "run", ("relay_sourcing.bootstrap._absent_for_test", "P05"))
    assert cli.main(["run", "--source", "x"]) == 4
    assert capsys.readouterr().err.strip() == "relay run: not implemented yet (P05)"


def test_s00_ac14_nested_import_error_not_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "broken_cli_target.py").write_text(
        "import a_dependency_that_does_not_exist_xyz\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(cli.DISPATCH, "run", ("broken_cli_target", "P05"))
    with pytest.raises(ModuleNotFoundError, match="a_dependency_that_does_not_exist_xyz"):
        cli.main(["run"])


def test_s00_ac14_usage_error_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 2
    assert cli.main(["--help"]) == 2
    assert cli.main(["nonsense"]) == 2
    err = capsys.readouterr().err
    assert "usage: relay" in err and "unknown command" in err


def test_s00_ac14_entry_point_is_declared() -> None:
    import tomllib

    root = Path(__file__).resolve().parents[3]
    scripts = tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts == {"relay": "relay_sourcing.cli:main"}
