import json

import pytest

from gridcast import cli
from gridcast.probe import Check


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    assert "gridcast" in capsys.readouterr().out


def test_command_required() -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main([])
    assert exit_info.value.code == 2


@pytest.mark.parametrize(("ok", "code"), [(True, 0), (False, 1)])
def test_probe_exit_code_and_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ok: bool, code: int
) -> None:
    checks = [Check("a", True, "fine"), Check("b", ok, "detail")]
    monkeypatch.setattr(cli, "run_probe", lambda *_: checks)

    assert cli.main(["probe"]) == code
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines == [
        {"name": "a", "ok": True, "detail": "fine"},
        {"name": "b", "ok": ok, "detail": "detail"},
    ]
