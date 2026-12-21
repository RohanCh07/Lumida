"""Single sign-on with OpenID Connect (0.6): "Sign in with Google" (Workspace and personal
Gmail accounts) or any OIDC provider (Okta, Microsoft Entra ID, Keycloak, Auth0).

The authorization-code flow with PKCE. The browser goes to the provider and comes back with
a one-time code; Lumida's server exchanges it for the ID token directly with the provider's
token endpoint over TLS. A token received that way is authenticated by TLS (OpenID Connect
Core 3.1.3.7), so no signature library is needed; its issuer, audience, expiry, nonce and
verified email are still checked. Then the person is matched to a Lumida account by email.

The fourth file allowed to open outbound connections (with ``alerting/notifier.py``,
``reasoning/llm.py`` and ``incidents/tickets.py``): only to the configured provider.
"""

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

from lumida.config import Settings

GOOGLE_ISSUER = "https://accounts.google.com"
DISCOVERY = "/.well-known/openid-configuration"
SCOPES = "openid email profile"
CALLBACK_PATH = "/api/v1/auth/sso/callback"
CLOCK_SKEW_SECONDS = 120
TIMEOUT_SECONDS = 15
DISCOVERY_TTL_SECONDS = 3600


class SsoError(Exception):
    """Sign-in didn't work; the message is safe to show to the person."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER: Any = urllib.request.build_opener(_NoRedirects)
_discovered: dict[str, tuple[float, dict[str, Any]]] = {}


@dataclass(frozen=True)
class SsoConfig:
    provider: str  # google | oidc
    issuer: str
    client_id: str
    client_secret: str
    label: str
    allowed_domains: frozenset[str]
    new_user_role: str  # none | viewer | reviewer
    only: bool


@dataclass(frozen=True)
class Started:
    url: str  # where to send the browser
    state: str
    nonce: str
    verifier: str


@dataclass(frozen=True)
class Identity:
    email: str
    name: str
    subject: str


def sso_config(settings: Settings) -> SsoConfig | None:
    """The configured provider, or None when single sign-on is off (or blocked offline)."""
    if settings.sso_provider == "none":
        return None
    if settings.sso_provider == "google":
        if settings.offline:
            return None  # offline: nothing reaches the internet
        issuer = GOOGLE_ISSUER
    else:
        issuer = (settings.sso_issuer or "").rstrip("/")
    secret = settings.sso_client_secret.get_secret_value() if settings.sso_client_secret else ""
    if not settings.sso_client_id or not secret or not issuer:
        more = " and LUMIDA_SSO_ISSUER" if settings.sso_provider == "oidc" else ""
        raise SsoError(f"single sign-on needs LUMIDA_SSO_CLIENT_ID, LUMIDA_SSO_CLIENT_SECRET{more}")
    if urlsplit(issuer).scheme != "https":
        raise SsoError("LUMIDA_SSO_ISSUER must be an https:// address")
    label = settings.sso_label or (
        "Sign in with Google" if settings.sso_provider == "google" else "Sign in with SSO"
    )
    listed = settings.sso_allowed_domains.split(",")
    domains = frozenset(d.strip().lower().lstrip("@") for d in listed if d.strip())
    return SsoConfig(settings.sso_provider, issuer, settings.sso_client_id, secret, label,
                     domains, settings.sso_new_user_role, settings.sso_only)  # fmt: skip


def _get_json(url: str) -> dict[str, Any]:
    if urlsplit(url).scheme != "https":
        raise SsoError("the sign-in provider must use https")
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - https checked above
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as reply:
            data = json.loads(reply.read().decode())
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise SsoError(f"couldn't reach the sign-in provider ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise SsoError("the sign-in provider sent something unexpected")
    return data


def discover(config: SsoConfig) -> dict[str, Any]:
    """The provider's endpoints, cached for an hour."""
    cached = _discovered.get(config.issuer)
    if cached and time.monotonic() - cached[0] < DISCOVERY_TTL_SECONDS:
        return cached[1]
    doc = _get_json(config.issuer + DISCOVERY)
    if doc.get("issuer", "").rstrip("/") != config.issuer:
        raise SsoError("the sign-in provider's discovery document names another issuer")
    for key in ("authorization_endpoint", "token_endpoint"):
        if urlsplit(str(doc.get(key, ""))).scheme != "https":
            raise SsoError(f"the sign-in provider has no https {key}")
    _discovered[config.issuer] = (time.monotonic(), doc)
    return doc


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start(config: SsoConfig, redirect_uri: str) -> Started:
    """Where to send the browser, with a fresh state, nonce and PKCE verifier (kept by the
    caller in a short-lived cookie and checked on the way back)."""
    doc = discover(config)
    state, nonce, verifier = (secrets.token_urlsafe(24), secrets.token_urlsafe(24),
                              secrets.token_urlsafe(48))  # fmt: skip
    params = {
        "response_type": "code", "client_id": config.client_id, "redirect_uri": redirect_uri,
        "scope": SCOPES, "state": state, "nonce": nonce,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256", "prompt": "select_account",
    }  # fmt: skip
    if config.provider == "google" and len(config.allowed_domains) == 1:
        params["hd"] = next(iter(config.allowed_domains))  # a hint; the check is below
    return Started(f"{doc['authorization_endpoint']}?{urlencode(params)}", state, nonce, verifier)


def _claims(id_token: str) -> dict[str, Any]:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise SsoError("the sign-in provider sent an unreadable ID token")
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError as exc:
        raise SsoError("the sign-in provider sent an unreadable ID token") from exc
    if not isinstance(payload, dict):
        raise SsoError("the sign-in provider sent an unreadable ID token")
    return payload


def check_claims(claims: dict[str, Any], config: SsoConfig, nonce: str, now: float) -> Identity:
    """Issuer, audience, expiry, nonce, a verified email, and an allowed domain."""
    if str(claims.get("iss", "")).rstrip("/") != config.issuer and not (
        config.provider == "google" and claims.get("iss") == "accounts.google.com"
    ):
        raise SsoError("the ID token comes from another issuer")
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if config.client_id not in audiences:
        raise SsoError("the ID token was issued for another application")
    if len(audiences) > 1 and claims.get("azp") != config.client_id:
        raise SsoError("the ID token was issued for another application")
    if not isinstance(claims.get("exp"), int | float) or claims["exp"] + CLOCK_SKEW_SECONDS < now:
        raise SsoError("the sign-in expired; try again")
    if not nonce or not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SsoError("the sign-in didn't match this browser; try again")
    email = str(claims.get("email", "")).strip().lower()
    if not email or "@" not in email:
        raise SsoError("the sign-in provider didn't share an email address")
    if claims.get("email_verified") not in (True, "true"):
        raise SsoError(f"{email} isn't verified with the sign-in provider")
    domain = email.rsplit("@", 1)[1]
    if config.allowed_domains and domain not in config.allowed_domains:
        raise SsoError(f"accounts from {domain} can't sign in here")
    return Identity(
        email=email, name=str(claims.get("name") or email), subject=str(claims.get("sub", ""))
    )


def finish(config: SsoConfig, code: str, verifier: str, nonce: str, redirect_uri: str) -> Identity:
    """Exchange the one-time code for the ID token (server to provider) and check it."""
    doc = discover(config)
    body = urlencode({
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "client_id": config.client_id, "client_secret": config.client_secret,
        "code_verifier": verifier,
    }).encode()  # fmt: skip
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    endpoint = doc["token_endpoint"]  # https, checked by discover()
    request = urllib.request.Request(endpoint, data=body, method="POST", headers=headers)  # noqa: S310
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as reply:
            tokens = json.loads(reply.read().decode())
    except urllib.error.HTTPError as exc:
        raise SsoError(f"the sign-in provider refused the sign-in (HTTP {exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise SsoError(f"couldn't reach the sign-in provider ({type(exc).__name__})") from exc
    if not isinstance(tokens, dict) or not isinstance(tokens.get("id_token"), str):
        raise SsoError("the sign-in provider sent no ID token")
    return check_claims(_claims(tokens["id_token"]), config, nonce, time.time())
