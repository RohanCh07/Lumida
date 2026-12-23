"""Logging in, personal API keys, people (admins) and the audit log, under ``/api/v1``."""

import secrets
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ValidationError

from lumida.accounts.sso import CALLBACK_PATH, SsoConfig, SsoError, sso_config
from lumida.accounts.sso import finish as sso_finish
from lumida.accounts.sso import start as sso_start_flow
from lumida.accounts.store import (
    AccountError,
    AccountNotFoundError,
    LoginFailedError,
    api_keys,
    audit_events,
    change_own_password,
    create_api_key,
    create_user,
    list_users,
    login,
    logout,
    revoke_api_key,
    set_disabled,
    set_password,
    set_role,
    sso_login,
)
from lumida.api.auth import DB, SESSION_COOKIE, Admin, Viewer, set_session_cookie
from lumida.api.schemas import (
    ApiKeyOut,
    AuditOut,
    Login,
    LoginOut,
    NewApiKey,
    NewApiKeyOut,
    NewUser,
    PasswordChange,
    PasswordReset,
    UserChange,
    UserOut,
)
from lumida.config import get_settings
from lumida.graph.models import AuditEvent, AuthToken, Role, User, utcnow

router = APIRouter(prefix="/api/v1")
LOGIN_FAILED = "wrong email or password, or the account is locked or disabled"


def user_out(u: User) -> UserOut:
    locked = u.locked_until is not None and u.locked_until > utcnow()
    return UserOut(
        id=u.id, email=u.email, name=u.name, role=u.role.value, created_at=u.created_at,
        created_by=u.created_by, last_login_at=u.last_login_at,
        disabled=u.disabled_at is not None, locked=locked,
    )  # fmt: skip


def _key_out(k: AuthToken) -> ApiKeyOut:
    return ApiKeyOut(id=k.id, label=k.label, created_at=k.created_at,
                     last_used_at=k.last_used_at, expires_at=k.expires_at)  # fmt: skip


# --- logging in ----------------------------------------------------------------------------

SSO_COOKIE = "lumida_sso"
SSO_COOKIE_PATH = "/api/v1/auth/sso"
SSO_COOKIE_SECONDS = 600


def sso_of(request: Request) -> SsoConfig | None:
    """The single sign-on set up for this server (``app.state.sso`` in tests)."""
    if hasattr(request.app.state, "sso"):
        found: SsoConfig | None = request.app.state.sso
        return found
    try:
        return sso_config(get_settings())
    except ValidationError:
        return None


def _callback_url(request: Request) -> str:
    base = getattr(request.app.state.web, "public_url", None) or str(request.base_url)
    return base.rstrip("/") + CALLBACK_PATH


class SsoInfo(BaseModel):
    provider: str
    label: str
    only: bool  # the web app offers no password login


@router.get("/auth/sso")
def sso_info(request: Request) -> SsoInfo | None:
    """What the login page offers (no login needed): the sign-in button, if any."""
    config = sso_of(request)
    return (
        SsoInfo(provider=config.provider, label=config.label, only=config.only) if config else None
    )


@router.get("/auth/sso/start")
def sso_start(request: Request) -> Response:
    """Off to the sign-in provider, with a state, nonce and PKCE verifier kept in a short-lived
    cookie that only the callback reads."""
    config = sso_of(request)
    if config is None:
        raise HTTPException(404, "single sign-on isn't set up on this server")
    try:
        started = sso_start_flow(config, _callback_url(request))
    except SsoError as exc:
        return RedirectResponse(f"/#/login?sso_error={quote(str(exc))}", status_code=303)
    response = RedirectResponse(started.url, status_code=303)
    response.set_cookie(
        SSO_COOKIE, ".".join((started.state, started.nonce, started.verifier)),
        max_age=SSO_COOKIE_SECONDS, path=SSO_COOKIE_PATH, httponly=True,
        samesite="lax",  # must come back with the provider's redirect, a top-level GET
        secure=request.url.scheme == "https" or getattr(request.app.state.web, "https", False),
    )  # fmt: skip
    return response


@router.get("/auth/sso/callback")
def sso_callback(
    request: Request,
    session: DB,
    code: str = "",
    state: str = "",
    error: str = "",
) -> Response:
    """Back from the provider: check the state, exchange the code, start a session."""

    def fail(message: str) -> Response:
        out = RedirectResponse(f"/#/login?sso_error={quote(message)}", status_code=303)
        out.delete_cookie(SSO_COOKIE, path=SSO_COOKIE_PATH)
        return out

    config = sso_of(request)
    if config is None:
        raise HTTPException(404, "single sign-on isn't set up on this server")
    address = request.client.host if request.client else "unknown"
    wait = request.app.state.login_limits.check(address, "sso")
    if wait:
        return fail(f"too many sign-in attempts; try again in {wait} seconds")
    if error:
        return fail("the sign-in was cancelled or refused by the provider")
    kept = request.cookies.get(SSO_COOKIE, "").split(".")
    if len(kept) != 3 or not state or not secrets.compare_digest(kept[0], state):
        request.app.state.login_limits.failed(address, "sso")
        return fail("the sign-in didn't match this browser; try again")
    try:
        who = sso_finish(config, code, kept[2], kept[1], _callback_url(request))
        token, row, _ = sso_login(
            session, who.email, who.name, request.app.state.policy,
            new_user_role=config.new_user_role,
            domain_listed=who.email.rsplit("@", 1)[1] in config.allowed_domains,
        )  # fmt: skip
    except SsoError as exc:
        request.app.state.login_limits.failed(address, "sso")
        return fail(str(exc))
    except LoginFailedError:
        session.commit()
        request.app.state.login_limits.failed(address, "sso")
        return fail(f"{who.email} has no Lumida account here; ask an admin to add you")
    session.commit()
    response = RedirectResponse("/#/", status_code=303)
    response.delete_cookie(SSO_COOKIE, path=SSO_COOKIE_PATH)
    set_session_cookie(response, request, token, row.expires_at or utcnow())
    return response


@router.post("/auth/login")
def log_in(body: Login, session: DB, request: Request, response: Response) -> LoginOut:
    """The one endpoint that needs no token. Scripts get the token in the answer; the web
    app asks for it in an HttpOnly cookie (``cookie: true``) that page scripts can't read.
    Failed attempts are limited per client address and per email (429 with ``Retry-After``)."""
    config = sso_of(request)
    if config is not None and config.only and body.cookie:
        raise HTTPException(403, f"this server signs people in with {config.label!r}")
    address = request.client.host if request.client else "unknown"
    wait = request.app.state.login_limits.check(address, body.email)
    if wait:
        raise HTTPException(429, f"too many login attempts; try again in {wait} seconds",
                            headers={"Retry-After": str(wait)})  # fmt: skip
    try:
        token, row, user = login(session, body.email, body.password, request.app.state.policy)
    except LoginFailedError:
        session.commit()  # failed attempts count towards the lockout and are audited
        request.app.state.login_limits.failed(address, body.email)
        raise HTTPException(401, LOGIN_FAILED) from None
    session.commit()
    expires = row.expires_at or utcnow()  # sessions always have one
    if body.cookie:
        set_session_cookie(response, request, token, expires)
        return LoginOut(token=None, expires_at=expires, user=user_out(user))
    return LoginOut(token=token, expires_at=expires, user=user_out(user))


@router.post("/auth/logout", status_code=204)
def log_out(session: DB, me: Viewer, response: Response) -> None:
    logout(session, me)
    session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/auth/me")
def whoami(session: DB, me: Viewer) -> UserOut:
    return user_out(session.get_one(User, me.user_id))


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, request: Request, session: DB, me: Viewer) -> None:
    """Change your own password. All your sessions end (log in again); your API keys keep
    working unless ``keep_api_keys`` is false. A wrong current password counts towards the
    lockout."""
    try:
        change_own_password(session, me, body.current_password, body.new_password,
                            request.app.state.policy, keep_api_keys=body.keep_api_keys)  # fmt: skip
    except AccountError:
        session.commit()  # the failed attempt counts
        raise
    session.commit()


@router.get("/auth/keys")
def keys(session: DB, me: Viewer) -> list[ApiKeyOut]:
    return [_key_out(k) for k in api_keys(session, me)]


@router.post("/auth/keys", status_code=201)
def new_key(body: NewApiKey, request: Request, session: DB, me: Viewer) -> NewApiKeyOut:
    """A personal key for scripts: it acts as you, with your role, until revoked (or for
    ``days``). Your password is needed again only where the admin turned that on."""
    try:
        raw, row = create_api_key(
            session, me, body.label, days=body.days, password=body.password,
            policy=request.app.state.policy,
        )  # fmt: skip
    except AccountError:
        session.commit()  # a wrong password counts towards the lockout
        raise
    session.commit()
    return NewApiKeyOut(key=raw, **_key_out(row).model_dump())


@router.delete("/auth/keys/{key_id}", status_code=204)
def delete_key(key_id: uuid.UUID, session: DB, me: Viewer) -> None:
    revoke_api_key(session, me, key_id)
    session.commit()


# --- people (admins) -----------------------------------------------------------------------


def _user(session: DB, me: Admin, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None or user.tenant_id != me.tenant_id:
        raise AccountNotFoundError(f"no person with id {user_id}")
    return user


@router.get("/users")
def users(session: DB, me: Admin) -> list[UserOut]:
    return [user_out(u) for u in list_users(session, me.tenant_id)]


@router.post("/users", status_code=201)
def add_user(body: NewUser, session: DB, me: Admin) -> UserOut:
    user = create_user(
        session, tenant_id=me.tenant_id, email=body.email, name=body.name,
        role=Role(body.role), password=body.password, by=me.email,
    )  # fmt: skip
    session.commit()
    return user_out(user)


@router.patch("/users/{user_id}")
def change_user(user_id: uuid.UUID, body: UserChange, session: DB, me: Admin) -> UserOut:
    user = _user(session, me, user_id)
    if user.id == me.user_id and (body.disabled or (body.role and body.role != "admin")):
        raise AccountError("you can't disable yourself or take away your own admin role")
    if body.role is not None and Role(body.role) is not user.role:
        set_role(session, user, Role(body.role), by=me.email)
    if body.disabled is not None and body.disabled != (user.disabled_at is not None):
        set_disabled(session, user, body.disabled, by=me.email)
    session.commit()
    return user_out(user)


@router.post("/users/{user_id}/password", status_code=204)
def reset_password(user_id: uuid.UUID, body: PasswordReset, session: DB, me: Admin) -> None:
    """A new password for someone: unlocks them and ends all their sessions and keys."""
    set_password(session, _user(session, me, user_id), body.password, by=me.email)
    session.commit()


# --- audit log -----------------------------------------------------------------------------


@router.get("/audit")
def audit_log(
    session: DB,
    me: Admin,
    action: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditOut]:
    """Newest first. ``action`` filters by prefix, e.g. ``auth`` or ``finding.review``."""
    events: list[AuditEvent] = audit_events(
        session, me.tenant_id, action=action, limit=limit, offset=offset
    )
    return [
        AuditOut(
            at=e.at,
            actor=e.actor,
            action=e.action,
            target_type=e.target_type,
            target_id=e.target_id,
            details=e.details,
        )
        for e in events
    ]
