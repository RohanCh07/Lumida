"""Which addresses Lumida answers to, and how it behaves behind HTTPS.

- **Host check (opt-in).** A web page the admin opens can point its own domain at the
  machine Lumida runs on ("DNS rebinding") and then talk to Lumida as if it were the same
  site. Setting ``LUMIDA_PUBLIC_URL`` or ``LUMIDA_ALLOWED_HOSTS`` closes that: Lumida then
  answers only to 127.0.0.1, localhost, [::1], any other IP address, the host of
  ``LUMIDA_PUBLIC_URL``, a specific ``LUMIDA_API_HOST`` and whatever
  ``LUMIDA_ALLOWED_HOSTS`` lists (``*`` turns the check off). With neither set, Lumida
  answers to any host name, as it always has, so existing setups keep working.
- **HTTPS.** Behind a TLS reverse proxy Lumida itself sees plain HTTP, so with
  ``LUMIDA_PUBLIC_URL=https://...`` the login cookie is always ``Secure`` and pages carry
  ``Strict-Transport-Security``.
- **API docs** (``/api/docs``) are on by default; ``LUMIDA_API_DOCS=false`` turns them
  off (their page loads Swagger's script from a CDN, which an offline site may not want).
"""

import ipaddress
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
    allowed_hosts: frozenset[str] | None = None  # None: any host (the default)
    https: bool = False  # served to people over HTTPS, whatever Lumida itself sees
    api_docs: bool = True
    public_url: str | None = None  # where people open Lumida (single sign-on's return address)

    def allows(self, host_header: str | None) -> bool:
        if self.allowed_hosts is None or "*" in self.allowed_hosts:
            return True
        name = host_name(host_header or "")
        # A rebinding page needs a domain name; a bare IP address can't be one.
        return name in self.allowed_hosts or is_ip_address(name)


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


def is_ip_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def web_security(
    *,
    public_url: str | None = None,
    allowed_hosts: str = "",
    bind_host: str | None = None,
    api_docs: bool = True,
) -> WebSecurity:
    """The host check is on only when ``public_url`` or ``allowed_hosts`` is set."""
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
    listed = {host_name(n) for n in allowed_hosts.split(",") if n.strip()}
    if not public_url and not listed:
        return WebSecurity(allowed_hosts=None, https=https, api_docs=api_docs,
                           public_url=public_url)  # fmt: skip
    names.update(listed)
    return WebSecurity(allowed_hosts=frozenset(names), https=https, api_docs=api_docs,
                       public_url=public_url)  # fmt: skip
