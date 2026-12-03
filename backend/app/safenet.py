"""Defensive HTTP client: SSRF protection, size limits, manual redirect validation."""
from __future__ import annotations

import ipaddress
import socket
import threading
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import settings


class FetchError(Exception):
    """A user-presentable network/validation error."""


_session: requests.Session | None = None
_session_lock = threading.Lock()


def session() -> requests.Session:
    global _session
    with _session_lock:
        if _session is None:
            s = requests.Session()
            retry = Retry(total=2, connect=2, read=1, backoff_factor=0.4,
                          status_forcelist=(502, 503, 504), allowed_methods=("GET",), respect_retry_after_header=True)
            adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64, max_retries=retry)
            s.mount("http://", adapter)
            s.mount("https://", adapter)
            _session = s
        return _session


def _blocked(ip: ipaddress._BaseAddress) -> bool:
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified)


def validate_url(url: str) -> str:
    """Raise FetchError unless url is a public http(s) URL (private hosts allowed only by setting)."""
    try:
        p = urlparse(url)
        host = p.hostname
        port = p.port
    except ValueError:
        raise FetchError("Invalid URL") from None
    if p.scheme not in ("http", "https"):
        raise FetchError("Only http:// and https:// URLs are allowed")
    if not host:
        raise FetchError("URL has no host name")
    if p.username or p.password:
        raise FetchError("URLs containing credentials are not allowed")
    if not settings.get("privacy.allow_private_hosts"):
        try:
            infos = socket.getaddrinfo(host, port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            raise FetchError(f"Could not resolve host '{host}'") from None
        for info in infos:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
            if _blocked(ip):
                raise FetchError("Blocked: this address points to a private or local network "
                                 "(change in Settings > Privacy if intended)")
    return url


def normalize_input_url(raw: str) -> str | None:
    """User-typed URL -> absolute http(s) URL, or None when it cannot be one."""
    raw = raw.strip().strip("\"'<>,;")
    if not raw or " " in raw:
        return None
    if "://" not in raw:
        if raw.startswith("//"):
            raw = "https:" + raw
        elif "." in raw.split("/")[0] or raw.startswith("localhost"):
            raw = "https://" + raw
        else:
            return None
    try:
        p = urlparse(raw)
        if p.scheme not in ("http", "https") or not p.hostname:
            return None
    except ValueError:
        return None
    return p._replace(fragment="").geturl()


def _friendly(e: Exception) -> str:
    if isinstance(e, (requests.ConnectTimeout, requests.ReadTimeout)):
        return "The site took too long to respond"
    if isinstance(e, requests.exceptions.SSLError):
        return "TLS/SSL error while connecting"
    if isinstance(e, requests.exceptions.ConnectionError):
        return "Could not connect to the site (network or DNS error)"
    if isinstance(e, requests.exceptions.TooManyRedirects):
        return "Too many redirects"
    return f"Network error: {type(e).__name__}"


def open_url(url: str, *, referer: str | None = None, accept: str = "*/*") -> tuple[requests.Response, str]:
    """GET with validated redirects. Returns (streaming response, final url). Caller must close the response."""
    timeout = settings.get("extraction.timeout")
    headers = {
        "User-Agent": settings.get("extraction.user_agent"),
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer and settings.get("privacy.send_referer"):
        headers["Referer"] = referer
    cur = url
    for _ in range(settings.get("advanced.max_redirects") + 1):
        validate_url(cur)
        try:
            r = session().get(cur, headers=headers, stream=True, timeout=(min(timeout, 10), timeout),
                              allow_redirects=False)
        except requests.RequestException as e:
            raise FetchError(_friendly(e)) from e
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location")
            r.close()
            if not loc:
                raise FetchError("Redirect without a destination")
            cur = urljoin(cur, loc)
            continue
        if r.status_code >= 400:
            code = r.status_code
            r.close()
            hint = {401: "login required", 403: "access denied by the site", 404: "not found",
                    410: "gone", 429: "rate limited by the site"}.get(code, "")
            raise FetchError(f"HTTP {code}" + (f" ({hint})" if hint else ""))
        return r, cur
    raise FetchError("Too many redirects")


def read_limited(r: requests.Response, max_bytes: int) -> bytes:
    declared = r.headers.get("Content-Length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise FetchError(f"File is larger than the {max_bytes // (1024 * 1024)} MB limit")
    buf = bytearray()
    try:
        for chunk in r.iter_content(65536):
            buf += chunk
            if len(buf) > max_bytes:
                raise FetchError(f"File is larger than the {max_bytes // (1024 * 1024)} MB limit")
    except requests.RequestException as e:
        raise FetchError(_friendly(e)) from e
    return bytes(buf)
