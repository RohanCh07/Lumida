"""Stage 4.3 against real Postgres: logging in and out, lockout after wrong passwords,
roles, personal API keys, people management, tenant isolation and the audit log."""

import io
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from lumida.accounts.store import (
    AccountError,
    AuthPolicy,
    LoginFailedError,
    create_user,
    find_user,
    login,
    set_disabled,
)
from lumida.api.app import create_app
from lumida.api.web_security import web_security
from lumida.config import get_settings
from lumida.db import create_db_engine
from lumida.detection.recording import record_finding
from lumida.graph.models import (
    AuditEvent,
    DataSource,
    FindingCategory,
    Role,
    Severity,
    SourceKind,
    Tenant,
    User,
    utcnow,
)
from lumida.ingestion.sources import add_source, default_tenant
from lumida.service.migrate import upgrade_to_head

PASSWORD = "a long test password"
ADMIN, REVIEWER, VIEWER = "admin@shop.example", "rev@shop.example", "view@shop.example"
OUTSIDER = "boss@other.example"  # in a second tenant


@pytest.fixture(scope="module")
def store(make_database: Callable[[], str]) -> Iterator[tuple[str, Engine]]:
    """Two tenants: ``default`` (source shop, one finding, three people) and ``other``
    (source theirs, one admin)."""
    url = make_database()
    upgrade_to_head(url)
    engine = create_db_engine(url)
    with Session(engine) as session:
        shop = add_source(session, name="shop", kind=SourceKind.POSTGRES, connection_ref="X")
        record_finding(
            session, source=shop, fingerprint="f1", category=FindingCategory.STRUCTURAL,
            check_name="missing_primary_key", severity=Severity.MEDIUM, title="no key",
            description="d", evidence={}, now=utcnow(),
        )  # fmt: skip
        for email, role in ((ADMIN, Role.ADMIN), (REVIEWER, Role.REVIEWER), (VIEWER, Role.VIEWER)):
            create_user(session, tenant_id=shop.tenant_id, email=email, name="", role=role,
                        password=PASSWORD, by="test")  # fmt: skip
        other = Tenant(name="other")
        session.add(other)
        session.flush()
        session.add(DataSource(tenant_id=other.id, name="theirs", kind=SourceKind.POSTGRES))
        create_user(session, tenant_id=other.id, email=OUTSIDER, name="", role=Role.ADMIN,
                    password=PASSWORD, by="test")  # fmt: skip
        session.commit()
    yield url, engine
    engine.dispose()


@pytest.fixture
def client(store: tuple[str, Engine]) -> Iterator[TestClient]:
    with TestClient(create_app(store[1])) as c:
        yield c


def _login(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    reply = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert reply.status_code == 200, reply.text
    return {"Authorization": f"Bearer {reply.json()['token']}"}


def _audit(engine: Engine, action: str) -> list[AuditEvent]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditEvent).where(AuditEvent.action == action)))


def test_log_in_look_and_log_out(client: TestClient) -> None:
    reply = client.post("/api/v1/auth/login", json={"email": " Rev@Shop.Example ", "password":
                                                    PASSWORD})  # fmt: skip
    assert reply.status_code == 200
    body = reply.json()
    assert body["token"].startswith("lmd_")
    assert (body["user"]["email"], body["user"]["role"]) == (REVIEWER, "reviewer")
    auth = {"Authorization": f"Bearer {body['token']}"}
    assert client.get("/api/v1/auth/me", headers=auth).json()["email"] == REVIEWER
    assert client.post("/api/v1/auth/logout", headers=auth).status_code == 204
    assert client.get("/api/v1/auth/me", headers=auth).status_code == 401  # that token is over


def test_wrong_passwords_lock_the_account(client: TestClient, store: tuple[str, Engine]) -> None:
    _, engine = store
    target = "locked@shop.example"
    with Session(engine) as session:
        create_user(session, tenant_id=default_tenant(session).id, email=target, name="",
                    role=Role.VIEWER, password=PASSWORD, by="test")  # fmt: skip
        session.commit()
    wrong = {"email": target, "password": "not the password"}
    unknown = client.post("/api/v1/auth/login", json={"email": "nobody@x.y", "password": "p"})
    first = client.post("/api/v1/auth/login", json=wrong)
    assert unknown.status_code == first.status_code == 401
    assert unknown.json() == first.json()  # never says whether the email exists
    for _ in range(4):
        client.post("/api/v1/auth/login", json=wrong)
    right = client.post("/api/v1/auth/login", json={"email": target, "password": PASSWORD})
    assert right.status_code == 401  # locked, even with the right password
    reasons = [e.details["reason"] for e in _audit(engine, "auth.login_failed")
               if e.actor == target]  # fmt: skip
    assert reasons[-2].endswith("locked for 15 minutes")
    assert reasons[-1] == "locked"

    admin = _login(client, ADMIN)
    user_id = next(u["id"] for u in client.get("/api/v1/users", headers=admin).json()
                   if u["email"] == target)  # fmt: skip
    reset = client.post(f"/api/v1/users/{user_id}/password", headers=admin,
                        json={"password": "a brand new password"})  # fmt: skip
    assert reset.status_code == 204
    _login(client, target, "a brand new password")  # unlocked


def test_roles(client: TestClient) -> None:
    viewer, reviewer, admin = (_login(client, e) for e in (VIEWER, REVIEWER, ADMIN))
    (finding,) = client.get("/api/v1/sources/shop/findings", headers=viewer).json()["items"]
    review = f"/api/v1/findings/{finding['id']}/review"

    refused = client.post(review, headers=viewer, json={"action": "confirm"})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "this needs the reviewer role (you are viewer)"
    assert client.post(review, headers=reviewer, json={"action": "confirm"}).status_code == 200
    assert client.get("/api/v1/users", headers=reviewer).status_code == 403
    assert client.get("/api/v1/audit", headers=reviewer).status_code == 403
    assert client.get("/api/v1/users", headers=admin).status_code == 200


def test_api_keys(client: TestClient) -> None:
    me = _login(client, REVIEWER)
    wrong = {"label": "jira sync", "password": "not my password"}
    assert client.post("/api/v1/auth/keys", headers=me, json=wrong).status_code == 409
    too_long = {"label": "x", "days": 3650}
    assert client.post("/api/v1/auth/keys", headers=me, json=too_long).status_code == 422
    made = client.post("/api/v1/auth/keys", headers=me, json={"label": "jira sync"})
    assert made.status_code == 201  # no password needed by default, as before
    key = made.json()
    assert key["expires_at"] is None  # works until revoked by default
    script = {"Authorization": f"Bearer {key['key']}"}
    assert client.get("/api/v1/auth/me", headers=script).json()["email"] == REVIEWER
    month = client.post("/api/v1/auth/keys", headers=me, json={"label": "ci", "days": 30}).json()
    assert timedelta(days=29) < _lasts(month) <= timedelta(days=30, minutes=1)
    listed = client.get("/api/v1/auth/keys", headers=me).json()
    assert [k["label"] for k in listed] == ["jira sync", "ci"]
    assert "key" not in listed[0]  # shown only once, when made
    assert client.delete(f"/api/v1/auth/keys/{key['id']}", headers=me).status_code == 204
    assert client.get("/api/v1/auth/me", headers=script).status_code == 401


def test_stricter_api_keys(store: tuple[str, Engine]) -> None:
    """LUMIDA_API_KEY_NEEDS_PASSWORD=true and LUMIDA_API_KEY_MAX_DAYS=30."""
    policy = AuthPolicy(key_needs_password=True, key_max_days=30)
    with TestClient(create_app(store[1], policy)) as client:
        me = _login(client, REVIEWER)
        about = client.get("/api/v1/about", headers=me).json()
        assert (about["key_needs_password"], about["key_max_days"]) == (True, 30)
        no_password = client.post("/api/v1/auth/keys", headers=me, json={"label": "x"})
        assert no_password.status_code == 409
        too_long = {"label": "x", "password": PASSWORD, "days": 90}
        assert client.post("/api/v1/auth/keys", headers=me, json=too_long).status_code == 409
        right = {"label": "x", "password": PASSWORD}
        made = client.post("/api/v1/auth/keys", headers=me, json=right)
        assert made.status_code == 201
        assert timedelta(days=29) < _lasts(made.json()) <= timedelta(days=30, minutes=1)


def _lasts(key: dict[str, str]) -> timedelta:
    return datetime.fromisoformat(key["expires_at"]) - datetime.fromisoformat(key["created_at"])


def test_changing_your_password(client: TestClient) -> None:
    email = VIEWER
    me = _login(client, email)
    key = client.post("/api/v1/auth/keys", headers=me, json={"label": "k"}).json()["key"]
    wrong = {"current_password": "nope", "new_password": "another long password"}
    assert client.post("/api/v1/auth/password", headers=me, json=wrong).status_code == 409
    short = {"current_password": PASSWORD, "new_password": "short"}
    assert client.post("/api/v1/auth/password", headers=me, json=short).status_code == 422
    change = {"current_password": PASSWORD, "new_password": "another long password"}
    assert client.post("/api/v1/auth/password", headers=me, json=change).status_code == 204
    assert client.get("/api/v1/auth/me", headers=me).status_code == 401  # sessions ended
    keyed = {"Authorization": f"Bearer {key}"}
    assert client.get("/api/v1/auth/me", headers=keyed).status_code == 200  # keys kept, as before
    back = {"current_password": "another long password", "new_password": PASSWORD,
            "keep_api_keys": False}  # fmt: skip
    assert client.post("/api/v1/auth/password", headers=_login(client, email,
                       "another long password"), json=back).status_code == 204  # fmt: skip
    # Asked to, a password change ends the API keys too (a stolen key stops working).
    assert client.get("/api/v1/auth/me", headers=keyed).status_code == 401


def test_admins_manage_people(client: TestClient, store: tuple[str, Engine]) -> None:
    admin = _login(client, ADMIN)
    new = {"email": "New@Shop.Example", "name": "Nia", "role": "viewer", "password": PASSWORD}
    made = client.post("/api/v1/users", headers=admin, json=new)
    assert made.status_code == 201
    assert (made.json()["email"], made.json()["created_by"]) == ("new@shop.example", ADMIN)
    assert client.post("/api/v1/users", headers=admin, json=new).status_code == 409
    weak = {**new, "email": "weak@shop.example", "password": "short"}
    assert client.post("/api/v1/users", headers=admin, json=weak).status_code == 422

    nia = _login(client, "new@shop.example")
    path = f"/api/v1/users/{made.json()['id']}"
    promoted = client.patch(path, headers=admin, json={"role": "reviewer"})
    assert promoted.json()["role"] == "reviewer"
    assert client.patch(path, headers=admin, json={"disabled": True}).json()["disabled"]
    assert client.get("/api/v1/auth/me", headers=nia).status_code == 401  # signed out at once
    login = {"email": "new@shop.example", "password": PASSWORD}
    assert client.post("/api/v1/auth/login", json=login).status_code == 401

    me = client.get("/api/v1/auth/me", headers=admin).json()
    myself = client.patch(f"/api/v1/users/{me['id']}", headers=admin, json={"role": "viewer"})
    assert myself.status_code == 409
    # The last admin can't be disabled, even from the CLI.
    with Session(store[1]) as session, pytest.raises(AccountError, match="last admin"):
        set_disabled(session, find_user(session, ADMIN), True, by="cli:test")


def test_tenants_see_only_their_own(client: TestClient) -> None:
    ours, theirs = _login(client, ADMIN), _login(client, OUTSIDER)
    assert [s["name"] for s in client.get("/api/v1/sources", headers=theirs).json()] == ["theirs"]
    assert client.get("/api/v1/sources/shop", headers=theirs).status_code == 404
    (finding,) = client.get("/api/v1/sources/shop/findings", headers=ours).json()["items"]
    assert client.get(f"/api/v1/findings/{finding['id']}", headers=theirs).status_code == 404
    review = {"action": "reject"}
    refused = client.post(f"/api/v1/findings/{finding['id']}/review", headers=theirs, json=review)
    assert refused.status_code == 404
    assert [u["email"] for u in client.get("/api/v1/users", headers=theirs).json()] == [OUTSIDER]
    their_log = client.get("/api/v1/audit", headers=theirs).json()
    assert {e["actor"] for e in their_log} <= {OUTSIDER, "test"}


def test_the_audit_log(client: TestClient) -> None:
    admin = _login(client, ADMIN)
    reviewer = _login(client, REVIEWER)
    (finding,) = client.get("/api/v1/sources/shop/findings", headers=reviewer).json()["items"]
    client.post(f"/api/v1/findings/{finding['id']}/review", headers=reviewer,
                json={"action": "resolve", "note": "fixed upstream"})  # fmt: skip
    log = client.get("/api/v1/audit", headers=admin, params={"action": "finding.review"}).json()
    newest = log[0]
    assert (newest["actor"], newest["target_id"]) == (REVIEWER, finding["id"])
    assert newest["details"]["to"] == "resolved"
    logins = client.get("/api/v1/audit", headers=admin, params={"action": "auth"}).json()
    assert {e["action"] for e in logins} >= {"auth.login", "auth.login_failed"}
    assert PASSWORD not in client.get("/api/v1/audit", headers=admin,
                                      params={"limit": 500}).text  # fmt: skip


def test_sessions_expire(store: tuple[str, Engine]) -> None:
    with TestClient(create_app(store[1], AuthPolicy(session_hours=0))) as c:
        auth = _login(c, REVIEWER)
        assert c.get("/api/v1/auth/me", headers=auth).status_code == 401


def test_the_first_admin_from_the_command_line(
    store: tuple[str, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    from lumida.cli import main

    url, engine = store
    monkeypatch.setenv("LUMIDA_DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
        assert main(["user", "add", "first@shop.example", "--role", "admin",
                     "--password-stdin"]) == 0  # fmt: skip
        assert main(["user", "role", "first@shop.example", "reviewer"]) == 0
        monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
        assert main(["user", "add", "weak@shop.example", "--password-stdin"]) == 1
    finally:
        get_settings.cache_clear()
    with Session(engine) as session:
        user = session.scalars(select(User).where(User.email == "first@shop.example")).one()
        assert (user.role, user.created_by.startswith("cli:")) == (Role.REVIEWER, True)
        assert session.scalar(select(User).where(User.email == "weak@shop.example")) is None


# --- the web app (Stage 4.4) -----------------------------------------------------------------


def test_the_web_app_logs_in_with_a_cookie(client: TestClient) -> None:
    body = {"email": REVIEWER, "password": PASSWORD, "cookie": True}
    reply = client.post("/api/v1/auth/login", json=body)
    assert reply.status_code == 200
    assert reply.json()["token"] is None  # it went into the cookie, out of the page's reach
    cookie = reply.headers["set-cookie"].lower()
    assert "lumida_session=lmd_" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert client.get("/api/v1/auth/me").json()["email"] == REVIEWER  # the browser sends it

    (finding,) = client.get("/api/v1/sources/shop/findings", params={"status": "all"}).json()[
        "items"
    ]
    review = f"/api/v1/findings/{finding['id']}/review"
    forged = client.post(review, json={"action": "reopen"})  # what another site could send
    assert forged.status_code == 403
    assert "X-Lumida-CSRF" in forged.json()["detail"]
    allowed = client.post(review, json={"action": "reopen"}, headers={"X-Lumida-CSRF": "1"})
    assert allowed.status_code in (200, 409)  # past the check; 409 = not allowed from its status

    out = client.post("/api/v1/auth/logout", headers={"X-Lumida-CSRF": "1"})
    assert out.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_the_web_app_is_served_with_a_strict_policy(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert '<script type="module" src="app.js">' in page.text
    assert "<script>" not in page.text  # no inline scripts (the policy would block them)
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert page.headers["x-frame-options"] == "DENY"
    for asset in ("app.js", "charts.js", "app.css", "mark.svg", "favicon.svg"):
        served = client.get(f"/{asset}")
        assert served.status_code == 200, asset
        assert served.headers["cache-control"] == "no-cache", asset  # never a stale script
    assert client.get("/api/docs").status_code == 200  # on unless LUMIDA_API_DOCS=false


def test_parallel_wrong_passwords_still_lock(store: tuple[str, Engine]) -> None:
    """Guesses sent at the same time must each count (the counter is updated under a row
    lock), so concurrency can't get around the lockout."""
    _, engine = store
    target = "parallel@shop.example"
    with Session(engine) as session:
        create_user(session, tenant_id=default_tenant(session).id, email=target, name="",
                    role=Role.VIEWER, password=PASSWORD, by="test")  # fmt: skip
        session.commit()
    policy = AuthPolicy(max_failures=5)

    def guess() -> None:
        with Session(engine) as session:
            with pytest.raises(LoginFailedError):
                login(session, target, "a wrong guess", policy)
            session.commit()

    threads = [threading.Thread(target=guess) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with Session(engine) as session:
        user = find_user(session, target)
        # Five counted (none lost to the race), then locked; the other seven were refused
        # as locked without counting. Without the row lock this ends at 1 or 2, unlocked.
        assert user.failed_logins == 5
        assert user.locked_until is not None


def test_login_attempts_are_rate_limited(store: tuple[str, Engine]) -> None:
    app = create_app(store[1], AuthPolicy(attempts_per_minute=3, attempts_per_hour=100))
    with TestClient(app) as client:
        right = {"email": VIEWER, "password": PASSWORD}
        oks = [client.post("/api/v1/auth/login", json=right).status_code for _ in range(5)]
        assert oks == [200] * 5  # a team behind one address isn't slowed: only failures count
        wrong = {"email": "nobody@shop.example", "password": "guess"}
        codes = [client.post("/api/v1/auth/login", json=wrong).status_code for _ in range(4)]
        assert codes == [401, 401, 401, 429]
        limited = client.post("/api/v1/auth/login", json={"email": ADMIN, "password": PASSWORD})
        assert limited.status_code == 429  # the right password too: not even checked
        assert int(limited.headers["Retry-After"]) >= 1


def test_behind_an_https_proxy_the_cookie_is_secure(store: tuple[str, Engine]) -> None:
    """With LUMIDA_PUBLIC_URL=https://..., Lumida sees plain HTTP from its proxy but still
    marks the login cookie Secure and asks browsers to stay on HTTPS."""
    web = web_security(public_url="https://lumida.shop.example")
    with TestClient(create_app(store[1], web=web), base_url="http://lumida.shop.example") as c:
        reply = c.post(
            "/api/v1/auth/login", json={"email": VIEWER, "password": PASSWORD, "cookie": True}
        )
        assert reply.status_code == 200
        cookie = reply.headers["set-cookie"].lower()
        assert "secure" in cookie
        assert "httponly" in cookie
        assert "samesite=strict" in cookie
        assert reply.headers["strict-transport-security"] == "max-age=31536000"
        assert c.get("/").headers["strict-transport-security"] == "max-age=31536000"
    with TestClient(create_app(store[1]), base_url="http://127.0.0.1") as plain:
        reply = plain.post(
            "/api/v1/auth/login", json={"email": VIEWER, "password": PASSWORD, "cookie": True}
        )
        assert "secure" not in reply.headers["set-cookie"].lower()  # localhost over http
        assert "strict-transport-security" not in reply.headers
