"""Single sign-on (0.6) without a provider: the settings, the redirect, and every check on
the ID token. The provider is a fake opener; nothing leaves the machine."""

import base64
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr

from lumida.accounts import sso
from lumida.accounts.sso import SsoConfig, SsoError, check_claims, sso_config
from lumida.config import Settings

ISSUER = "https://login.example.com/realms/acme"
CONFIG = SsoConfig("oidc", ISSUER, "lumida", "secret", "Sign in", frozenset({"acme.com"}),
                   "none", False)  # fmt: skip


def _settings(**kw: Any) -> Settings:
    return Settings(database_url="postgresql://x/y", **kw)


def test_settings() -> None:
    assert sso_config(_settings()) is None
    google = sso_config(_settings(sso_provider="google", sso_client_id="id",
                                  sso_client_secret=SecretStr("s"),
                                  sso_allowed_domains="Acme.com, @gmail.com"))  # fmt: skip
    assert google is not None
    assert google.issuer == "https://accounts.google.com"
    assert google.label == "Sign in with Google"
    assert google.allowed_domains == {"acme.com", "gmail.com"}
    offline = _settings(sso_provider="google", sso_client_id="id",
                        sso_client_secret=SecretStr("s"), offline=True)  # fmt: skip
    assert sso_config(offline) is None  # Google is on the internet
    with pytest.raises(SsoError, match="LUMIDA_SSO_ISSUER"):
        sso_config(_settings(sso_provider="oidc", sso_client_id="id",
                             sso_client_secret=SecretStr("s")))  # fmt: skip
    with pytest.raises(SsoError, match="https"):
        sso_config(_settings(sso_provider="oidc", sso_client_id="id", sso_issuer="http://x",
                             sso_client_secret=SecretStr("s")))  # fmt: skip


def _claims(**kw: Any) -> dict[str, Any]:
    return {"iss": ISSUER, "aud": "lumida", "exp": time.time() + 300, "nonce": "n1",
            "email": "Dana@Acme.com", "email_verified": True, "name": "Dana", "sub": "42",
            **kw}  # fmt: skip


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"iss": "https://evil.example.com"}, "another issuer"),
        ({"aud": "someone-else"}, "another application"),
        ({"aud": ["lumida", "x"], "azp": "x"}, "another application"),
        ({"exp": time.time() - 3600}, "expired"),
        ({"nonce": "other"}, "didn't match"),
        ({"email_verified": False}, "isn't verified"),
        ({"email": "dana@other.com"}, "other.com can't sign in"),
        ({"email": ""}, "email address"),
    ],
)
def test_every_claim_is_checked(change: dict[str, Any], message: str) -> None:
    with pytest.raises(SsoError, match=message):
        check_claims(_claims(**change), CONFIG, "n1", time.time())


def test_good_claims() -> None:
    who = check_claims(_claims(), CONFIG, "n1", time.time())
    assert (who.email, who.name, who.subject) == ("dana@acme.com", "Dana", "42")


class FakeProvider:
    def __init__(self, id_claims: dict[str, Any]) -> None:
        self.id_claims = id_claims
        self.posted: dict[str, list[str]] = {}

    def open(self, request: Any, timeout: float) -> Any:
        url = request.full_url
        if url.endswith("/.well-known/openid-configuration"):
            body: dict[str, Any] = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/auth",
                                    "token_endpoint": ISSUER + "/token"}  # fmt: skip
        else:
            self.posted = parse_qs(request.data.decode())
            payload = base64.urlsafe_b64encode(json.dumps(self.id_claims).encode()).decode()
            body = {"id_token": f"x.{payload.rstrip('=')}.sig", "access_token": "a"}
        return _Reply(json.dumps(body).encode())


class _Reply:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def read(self) -> bytes:
        return self.data

    def __enter__(self) -> "_Reply":
        return self

    def __exit__(self, *_: object) -> None:
        pass


def test_start_and_finish(monkeypatch: pytest.MonkeyPatch) -> None:
    sso._discovered.clear()
    fake = FakeProvider({})
    monkeypatch.setattr(sso, "_OPENER", fake)
    started = sso.start(CONFIG, "https://lumida.acme.com/api/v1/auth/sso/callback")
    query = parse_qs(urlsplit(started.url).query)
    assert started.url.startswith(ISSUER + "/auth?")
    assert query["state"] == [started.state]
    assert query["nonce"] == [started.nonce]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid email profile"]
    fake.id_claims = _claims(nonce=started.nonce)
    who = sso.finish(CONFIG, "code1", started.verifier, started.nonce,
                     "https://lumida.acme.com/api/v1/auth/sso/callback")  # fmt: skip
    assert who.email == "dana@acme.com"
    assert fake.posted["code_verifier"] == [started.verifier]
    assert fake.posted["client_secret"] == ["secret"]
