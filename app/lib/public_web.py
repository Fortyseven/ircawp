"""
Fetching web pages chosen by users or the model.

The bot runs inside a private network, so these URLs must not reach it: otherwise
anyone in the channel could read internal services through the bot. Every
connection, including each redirect, is checked and made to the address that was
checked, so a hostname can't resolve differently between the two.
"""

from __future__ import annotations

import ipaddress
import select
import socket
import socketserver
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.util.connection import create_connection

USER_AGENT = "SmallChatBot/1.0 (python-requests)"
TIMEOUT = (5, 15)
MAX_SECONDS = 20
MAX_BYTES = 3_000_000

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedAddress(Exception):
    """The URL points somewhere other than the public internet."""


class FetchError(Exception):
    """The page couldn't be fetched or isn't readable text."""


def is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        # These wrap an IPv4 address, which is what decides
        inner = ip.ipv4_mapped or ip.sixtofour
        if ip in _NAT64:
            inner = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if inner:
            ip = inner
    return ip.is_global and not ip.is_multicast


def resolve_public(host: str, port: int) -> list[str]:
    """Resolve a host to its addresses, refusing if any of them is private."""
    host = host.strip("[]")
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise FetchError(f"couldn't find the host {host!r}") from e
    addresses = [info[4][0] for info in found]
    if not addresses or not all(is_public_ip(a) for a in addresses):
        raise BlockedAddress(f"{host!r} is not on the public internet")
    return addresses


def connect_public(host: str, port: int, timeout=None) -> socket.socket:
    """Connect to a host, using only the addresses that were checked."""
    error: OSError | None = None
    for address in resolve_public(host, port):
        try:
            return create_connection((address, port), timeout)
        except OSError as e:
            error = e
    raise error


def check_public_url(url: str) -> None:
    """Raise unless `url` is an http(s) URL on the public internet."""
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as e:
        raise FetchError("not a valid URL") from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("only http and https URLs are supported")
    resolve_public(parts.hostname, port)


class _PublicMixin:
    def _new_conn(self):
        # TLS still verifies against self.host; only the socket uses the address
        return connect_public(self.host, self.port, self.timeout)


class _HTTPConnection(_PublicMixin, HTTPConnection):
    pass


class _HTTPSConnection(_PublicMixin, HTTPSConnection):
    pass


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _HTTPConnection


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection


class _PublicAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _HTTPPool,
            "https": _HTTPSPool,
        }


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # a proxy would connect on our behalf, unchecked
    session.headers["User-Agent"] = USER_AGENT
    session.max_redirects = 5
    session.mount("http://", _PublicAdapter())
    session.mount("https://", _PublicAdapter())
    return session


def html_to_text(html: str | bytes) -> str:
    """Readable text of a page, led by its title."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "title"]):
        tag.decompose()
    lines = (" ".join(line.split()) for line in soup.get_text("\n").splitlines())
    body = "\n".join(line for line in lines if line)
    return f"{title}\n\n{body}".strip()


def fetch_text(url: str) -> str:
    """
    Fetch a public page and return its readable text.

    Raises:
        BlockedAddress: if the URL, or a redirect, leads to a private address
        FetchError: for any other failure
    """
    check_public_url(url)
    deadline = time.monotonic() + MAX_SECONDS
    try:
        with _session() as session, session.get(
            url, timeout=TIMEOUT, stream=True
        ) as response:
            if not response.ok:
                raise FetchError(f"the site returned HTTP {response.status_code}")
            kind = response.headers.get("Content-Type", "text/html").split(";")[0]
            kind = kind.strip().lower()
            if not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
                raise FetchError(f"it isn't a readable page (type {kind})")

            body = b""
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) >= MAX_BYTES or time.monotonic() > deadline:
                    break
            encoding = response.encoding or "utf-8"
    except requests.exceptions.Timeout as e:
        raise FetchError("the site took too long to respond") from e
    except requests.exceptions.RequestException as e:
        raise FetchError(f"the request failed ({type(e).__name__})") from e

    if "html" in kind:
        return html_to_text(body)
    try:
        return body.decode(encoding, errors="replace").strip()
    except LookupError:
        return body.decode("utf-8", errors="replace").strip()


class _ProxyHandler(socketserver.StreamRequestHandler):
    """Forwards one browser connection, if it goes to a public address."""

    timeout = 30

    def handle(self) -> None:
        try:
            self._forward()
        except (OSError, ValueError):
            pass  # The browser sees a closed connection

    def _forward(self) -> None:
        method, target, _ = self.rfile.readline(65536).decode("latin-1").split()
        headers = []
        while (line := self.rfile.readline(65536)) not in (b"\r\n", b"\n", b""):
            headers.append(line)

        tunnel = method == "CONNECT"
        parts = urlsplit(f"//{target}" if tunnel else target)
        try:
            upstream = connect_public(
                parts.hostname or "", parts.port or (443 if tunnel else 80), 10
            )
        except (BlockedAddress, FetchError, OSError):
            self.wfile.write(b"HTTP/1.1 502 Blocked\r\nContent-Length: 0\r\n\r\n")
            return

        with upstream:
            if tunnel:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
            else:
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                skip = (b"connection:", b"proxy-connection:")
                kept = [h for h in headers if not h.lower().startswith(skip)]
                upstream.sendall(
                    f"{method} {path} HTTP/1.1\r\n".encode("latin-1")
                    + b"".join(kept)
                    + b"Connection: close\r\n\r\n"
                )
            self._relay(upstream)

    def _relay(self, upstream: socket.socket) -> None:
        # Anything the browser sent early is already in rfile's buffer
        self.connection.setblocking(False)
        early = self.rfile.read1(65536) if self.rfile.peek(1) else b""
        self.connection.settimeout(self.timeout)
        if early:
            upstream.sendall(early)
        pair = {self.connection: upstream, upstream: self.connection}
        while ready := select.select(list(pair), [], [], self.timeout)[0]:
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                pair[source].sendall(data)


class _ProxyServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False


@contextmanager
def public_only_proxy():
    """
    Run a local HTTP proxy that only reaches the public internet; yields its URL.

    A browser follows redirects and loads whatever a page asks for, so checking
    the first URL isn't enough. This checks every connection it makes.
    """
    with _ProxyServer(("127.0.0.1", 0), _ProxyHandler) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
