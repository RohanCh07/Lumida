"""Single sign-on (0.6) end to end against real Postgres, with a fake provider: the
redirect, the callback, the session cookie, and the ways it must refuse."""

import base64
import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from lumida.accounts import sso
from lumida.accounts.sso import SsoConfig
from lumida.accounts.store import create_user
from lumida.api.app import create_app
from lumida.db import create_db_engine
from lumida.graph.models import AuditEvent, Role, User
from lumida.ingestion.sources import default_tenant
from lumida.service.migrate import upgrade_to_head

ISSUER = "https://login.example.com/realms/acme"


class _Reply:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def read(self) -> bytes:
        return self.data

    def __enter__(self) -> "_Reply":
        return self

    def __exit__(self, *_: object) -> None:
        pass


class FakeProvider:
    """The provider's discovery document and token endpoint; the ID token carries
    ``id_claims``."""

    def __init__(self, id_claims: dict[str, Any]) -> None:
        self.id_claims = id_claims

    def open(self, request: Any, timeout: float) -> _Reply:
        if request.full_url.endswith("/.well-known/openid-configuration"):
            body: dict[str, Any] = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/auth",
                                    "token_endpoint": ISSUER + "/token"}  # fmt: skip
        else:
            payload = base64.urlsafe_b64encode(json.dumps(self.id_claims).encode()).decode()
            body = {"id_token": f"x.{payload.rstrip('=')}.sig"}
        return _Reply(json.dumps(body).encode())


CONFIG = SsoConfig("oidc", ISSUER, "lumida", "secret", "Sign in with Acme",
                   frozenset({"acme.com"}), "none", False)  # fmt: skip


def _sign_in(client: TestClient, fake: FakeProvider, email: str) -> tuple[int, str]:
    started = client.get("/api/v1/auth/sso/start", follow_redirects=False)
    assert started.status_code == 303
    query = parse_qs(urlsplit(started.headers["location"]).query)
    fake.id_claims = {"iss": ISSUER, "aud": "lumida", "exp": time.time() + 300,
                      "nonce": query["nonce"][0], "email": email,
                      "email_verified": True}  # fmt: skip
    back = client.get("/api/v1/auth/sso/callback", follow_redirects=False,
                      params={"code": "c", "state": query["state"][0]})  # fmt: skip
    return back.status_code, unquote(back.headers.get("location", ""))


def test_single_sign_on(make_database: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    url = make_database()
    upgrade_to_head(url)
    engine = create_db_engine(url)
    with Session(engine) as session:
        tenant = default_tenant(session)
        create_user(session, tenant_id=tenant.id, email="dana@acme.com", name="Dana",
                    role=Role.REVIEWER, password="a long test password", by="test")  # fmt: skip
        session.commit()
    sso._discovered.clear()
    fake = FakeProvider({})
    monkeypatch.setattr(sso, "_OPENER", fake)
    app = create_app(engine)
    app.state.sso = CONFIG
    with TestClient(app) as client:
        assert client.get("/api/v1/auth/sso").json()["label"] == "Sign in with Acme"
        code, where = _sign_in(client, fake, "Dana@acme.com")
        assert (code, where) == (303, "/#/")
        assert client.get("/api/v1/auth/me").json()["email"] == "dana@acme.com"

    with TestClient(app) as client:  # a stranger from an allowed domain: no account
        code, where = _sign_in(client, fake, "eve@acme.com")
        assert "has no Lumida account" in where
        assert client.get("/api/v1/auth/me").status_code == 401
        # a callback without the browser's cookie (another site sending someone here)
        client.cookies.clear()
        back = client.get("/api/v1/auth/sso/callback", params={"code": "c", "state": "s"},
                          follow_redirects=False)  # fmt: skip
        assert "didn't match this browser" in unquote(back.headers["location"])

    app.state.sso = SsoConfig("oidc", ISSUER, "lumida", "secret", "Sign in",
                              frozenset({"acme.com"}), "viewer", True)  # fmt: skip
    with TestClient(app) as client:  # auto-create, and password logins off in the web app
        code, where = _sign_in(client, fake, "eve@acme.com")
        assert where == "/#/"
        assert client.get("/api/v1/auth/me").json()["role"] == "viewer"
        refused = client.post("/api/v1/auth/login", json={"email": "dana@acme.com",
                              "password": "a long test password", "cookie": True})  # fmt: skip
        assert refused.status_code == 403
        script = client.post("/api/v1/auth/login", json={"email": "dana@acme.com",
                             "password": "a long test password"})  # fmt: skip
        assert script.status_code == 200  # scripts may still log in with a password
    with Session(engine) as session:
        assert session.scalar(select(User.created_by).where(User.email == "eve@acme.com")) == (
            "single sign-on"
        )
        vias = [e.details.get("via") for e in session.scalars(
            select(AuditEvent).where(AuditEvent.action == "auth.login"))]  # fmt: skip
        assert vias.count("sso") == 2
    engine.dispose()
