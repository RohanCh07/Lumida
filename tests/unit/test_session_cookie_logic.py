"""The login cookie's expiry date, whatever time zone the stored time carries."""

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import Request, Response

from lumida.api.auth import SESSION_COOKIE, set_session_cookie


def _request() -> Request:
    app = SimpleNamespace(state=SimpleNamespace(web=SimpleNamespace(https=False)))
    scope = {"type": "http", "scheme": "http", "path": "/", "headers": [], "app": app,
             "server": ("127.0.0.1", 8000), "query_string": b"", "method": "POST"}  # fmt: skip
    return Request(scope)


@pytest.mark.parametrize(
    "tz",
    [UTC, ZoneInfo("Etc/UTC"), ZoneInfo("Asia/Kolkata"), timezone(timedelta(hours=-5))],
)
def test_cookie_expiry_accepts_any_time_zone(tz: timezone | ZoneInfo) -> None:
    # Postgres returns timestamptz in the server's zone (often Etc/UTC), not timezone.utc.
    expires = datetime(2026, 12, 14, 7, 30, tzinfo=UTC).astimezone(tz)
    response = Response()
    set_session_cookie(response, _request(), "token", expires)
    header = response.headers["set-cookie"]
    assert header.startswith(f"{SESSION_COOKIE}=token")
    assert "expires=Mon, 14 Dec 2026 07:30:00 GMT" in header
