import pytest

from gridcast.storage.runs import run_url_from_env, trigger_from_env


@pytest.mark.parametrize(
    ("event", "trigger"),
    [(None, "local"), ("schedule", "schedule"), ("workflow_dispatch", "manual"), ("push", "push")],
)
def test_trigger(monkeypatch: pytest.MonkeyPatch, event: str | None, trigger: str) -> None:
    if event is None:
        monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    else:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    assert trigger_from_env() == trigger


def test_run_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    assert run_url_from_env() is None
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    assert run_url_from_env() == "https://github.com/o/r/actions/runs/42"
