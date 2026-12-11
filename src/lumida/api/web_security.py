"""Which addresses Lumida answers to, and how it behaves behind HTTPS.

- **Host check.** Lumida listens on 127.0.0.1 by default, but a web page the admin opens
  can point its own domain at 127.0.0.1 ("DNS rebinding") and then talk to Lumida as if
  it were the same site. Answering only to known host names closes that: 127.0.0.1,
  localhost and [::1], the host of ``LUMIDA_PUBLIC_URL``, a specific ``LUMIDA_API_HOST``,
  and whatever ``LUMIDA_ALLOWED_HOSTS`` lists (``*`` turns the check off).
- **HTTPS.** Behind a TLS reverse proxy Lumida itself sees plain HTTP, so with
  ``LUMIDA_PUBLIC_URL=https://...`` the login cookie is always ``Secure`` and pages carry
  ``Strict-Transport-Security``.
- **API docs** (``/api/docs``) load Swagger's script from a CDN, so they're off unless
  ``LUMIDA_API_DOCS=true``.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
ANY_ADDRESS = ("", "0.0.0.0", "::")  # noqa: S104 (names, not a bind)
HSTS = "max-age=31536000"
BAD_HOST_MESSAGE = (
    "Lumida doesn't answer to this address. If it's yours, add its host name to "
    "LUMIDA_ALLOWED_HOSTS (or set LUMIDA_PUBLIC_URL) and restart Lumida.\n"
)


@dataclass(frozen=True)
class WebSecurity:
    allowed_hosts: frozenset[str] | None = None  # None: any host (tests, embedding)
    https: bool = False  # served to people over HTTPS, whatever Lumida itself sees
    api_docs: bool = False

    def allows(self, host_header: str | None) -> bool:
        if self.allowed_hosts is None or "*" in self.allowed_hosts:
            return True
        return host_name(host_header or "") in self.allowed_hosts


LOCAL_ONLY = WebSecurity(allowed_hosts=frozenset(LOCAL_HOSTS))


def host_name(value: str) -> str:
    """``Host`` header or URL host to a bare, lower-case name: no port, brackets or final
    dot (``[::1]:8000`` -> ``::1``, ``Lumida.Example.com.:443`` -> ``lumida.example.com``)."""
    value = value.strip().lower()
    if value.startswith("["):  # IPv6, maybe with a port
        return value[1:].split("]", 1)[0]
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def web_security(
    *,
    public_url: str | None = None,
    allowed_hosts: str = "",
    bind_host: str | None = None,
    api_docs: bool = False,
) -> WebSecurity:
    names = set(LOCAL_HOSTS)
    https = False
    if public_url:
        parts = urlsplit(public_url.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"LUMIDA_PUBLIC_URL must look like https://lumida.example.com, "
                             f"not {public_url!r}")  # fmt: skip
        names.add(host_name(parts.hostname))
        https = parts.scheme == "https"
    if bind_host and bind_host.strip() not in ANY_ADDRESS:
        names.add(host_name(bind_host))
    names.update(host_name(n) for n in allowed_hosts.split(",") if n.strip())
    return WebSecurity(allowed_hosts=frozenset(names), https=https, api_docs=api_docs)
