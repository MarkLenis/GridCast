from collections.abc import Callable

import httpx
import pytest

from gridcast.errors import SourceUnavailableError
from gridcast.sources.http import get_json
from tests.conftest import Handler, json_response

MakeClient = Callable[[Handler], httpx.Client]


def sequence(*responses: httpx.Response | Exception) -> tuple[Handler, list[int]]:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        item = responses[min(len(calls), len(responses)) - 1]
        if isinstance(item, Exception):
            raise item
        return item

    return handler, calls


@pytest.mark.parametrize(
    "first", [httpx.Response(503), httpx.Response(429), httpx.ConnectError("reset")]
)
def test_transient_failure_is_retried(
    make_client: MakeClient, first: httpx.Response | Exception
) -> None:
    handler, calls = sequence(first, json_response({"ok": 1}))
    assert get_json(make_client(handler), "https://x.test", {}) == {"ok": 1}
    assert len(calls) == 2


def test_gives_up_after_three_attempts(make_client: MakeClient) -> None:
    handler, calls = sequence(httpx.ConnectError("down"))
    with pytest.raises(SourceUnavailableError, match="down"):
        get_json(make_client(handler), "https://x.test", {})
    assert len(calls) == 3


def test_client_error_is_not_retried(make_client: MakeClient) -> None:
    handler, calls = sequence(httpx.Response(404))
    with pytest.raises(SourceUnavailableError):
        get_json(make_client(handler), "https://x.test", {})
    assert len(calls) == 1
