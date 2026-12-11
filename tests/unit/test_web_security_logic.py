"""Which host names Lumida answers to (DNS rebinding), HTTPS behind a proxy, and the API
docs switch, without a database."""

import json
import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from lumida.api.app import create_app, create_setup_app
from lumida.api.web_security import LOCAL_HOSTS, WebSecurity, host_name, web_security
from lumida.graph.models import utcnow
from lumida.service.first_run import SetupState
from lumida.service.health import start_health_server
from lumida.service.runner import ServiceState

ENGINE_URL = "postgresql+psycopg://nobody@127.0.0.1:1/none"  # never connects


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("127.0.0.1:8000", "127.0.0.1"),
        ("LocalHost", "localhost"),
        ("[::1]:8000", "::1"),
        ("[::1]", "::1"),
        ("Lumida.Shop.Example.:443", "lumida.shop.example"),
        ("", ""),
    ],
)
def test_host_names(header: str, name: str) -> None:
    assert host_name(header) == name


def test_which_hosts_are_allowed() -> None:
    default = web_security()
    assert default.allowed_hosts == frozenset(LOCAL_HOSTS)
    assert not default.https
    assert not default.api_docs
    assert default.allows("localhost:8000")
    assert default.allows("[::1]:8000")
    assert not default.allows("attacker.example")
    assert not default.allows(None)

    behind_proxy = web_security(
        public_url="https://Lumida.Shop.Example/",
        allowed_hosts="lumida.internal, 10.0.0.5",
        bind_host="0.0.0.0",  # noqa: S104 (any address adds no name)
    )
    assert behind_proxy.https
    assert behind_proxy.allowed_hosts == frozenset(
        {*LOCAL_HOSTS, "lumida.shop.example", "lumida.internal", "10.0.0.5"}
    )
    assert web_security(bind_host="192.168.1.20").allows("192.168.1.20:8000")
    assert web_security(allowed_hosts="*").allows("anything.example")
    assert WebSecurity().allows("anything.example")  # no list: tests and embedding
    with pytest.raises(ValueError, match="LUMIDA_PUBLIC_URL"):
        web_security(public_url="lumida.shop.example")


def test_unknown_hosts_are_refused() -> None:
    app = create_app(create_engine(ENGINE_URL), web=web_security())
    ok = TestClient(app, base_url="http://127.0.0.1:8000")
    assert ok.get("/").status_code == 200
    rebound = TestClient(app, base_url="http://attacker.example")
    for path in ("/", "/api/setup/status", "/api/v1/auth/me"):
        reply = rebound.get(path)
        assert reply.status_code == 400, path
        assert "LUMIDA_ALLOWED_HOSTS" in reply.text
        assert "attacker" not in reply.text  # the host isn't echoed back
    setup = TestClient(create_setup_app(SetupState(code="x")), base_url="http://attacker.example")
    assert setup.get("/api/setup/status").status_code == 400  # setup is local only


def test_api_docs_only_when_asked() -> None:
    engine = create_engine(ENGINE_URL)
    assert TestClient(create_app(engine)).get("/api/docs").status_code == 404
    docs = TestClient(create_app(engine, web=WebSecurity(api_docs=True)))
    assert docs.get("/api/docs").status_code == 200
    assert "/api/v1/sources" in docs.get("/api/openapi.json").json()["paths"]


def test_the_health_endpoint_checks_the_host_too() -> None:
    state = ServiceState(started_at=utcnow())
    state.heartbeat = utcnow()
    server = start_health_server(state, "127.0.0.1", 0, 60.0, allowed_hosts=frozenset(LOCAL_HOSTS))
    port = server.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as ok:
            assert json.load(ok)["status"] == "ok"
        rebound = urllib.request.Request(
            f"http://127.0.0.1:{port}/healthz", headers={"Host": "attacker.example"}
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(rebound, timeout=5)  # noqa: S310
        assert refused.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
