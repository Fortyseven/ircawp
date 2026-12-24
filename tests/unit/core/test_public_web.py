"""The bot must not let users or web pages reach its private network."""

import http.server
import threading
from unittest.mock import MagicMock

import pytest
import requests

from app.lib import network, public_web
from app.lib.public_web import BlockedAddress, fetch_text, is_public_ip, public_only_proxy

pytestmark = pytest.mark.unit


@pytest.fixture
def servers(monkeypatch):
    """
    Two local servers: one treated as public, one private.

    The public one redirects /redirect to the private one. Yields
    (public URL, private URL, paths the private server was asked for).
    """
    started, private_hits = [], []

    def serve(respond):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                respond(self)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        started.append(server)
        return server.server_address[1]

    def private(request):
        private_hits.append(request.path)
        request.send_response(200)
        request.end_headers()
        request.wfile.write(b"secret")

    def public(request):
        if request.path == "/redirect":
            request.send_response(302)
            request.send_header("Location", f"http://127.0.0.1:{private_port}/")
            request.end_headers()
            return
        request.send_response(200)
        request.send_header("Content-Type", "text/html")
        request.end_headers()
        request.wfile.write(b"<title>Hi</title><p>public page</p>")

    private_port, public_port = serve(private), serve(public)
    real = public_web.resolve_public
    monkeypatch.setattr(
        public_web,
        "resolve_public",
        lambda host, port: ["127.0.0.1"] if port == public_port else real(host, port),
    )
    yield (
        f"http://127.0.0.1:{public_port}",
        f"http://127.0.0.1:{private_port}",
        private_hits,
    )
    for server in started:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.5",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fe80::1%eth0",
        "::ffff:192.168.1.5",
        "64:ff9b::c0a8:105",
        "2002:c0a8:105::1",
    ],
)
def test_private_addresses(address):
    assert not is_public_ip(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(address):
    assert is_public_ip(address)


@pytest.mark.parametrize("addresses", [["192.168.1.5"], ["8.8.8.8", "192.168.1.5"]])
def test_hostname_with_a_private_address_is_blocked(monkeypatch, addresses):
    monkeypatch.setattr(
        public_web.socket,
        "getaddrinfo",
        lambda *a, **k: [(None, None, None, "", (ip, 80)) for ip in addresses],
    )
    with pytest.raises(BlockedAddress):
        fetch_text("http://innocent.example/")


def test_fetch_text_reads_public_pages(servers):
    public, _, _ = servers
    assert fetch_text(public) == "Hi\n\npublic page"


@pytest.mark.parametrize("path", ["private", "redirect"])
def test_fetch_text_never_reaches_a_private_server(servers, path):
    public, private, hits = servers
    with pytest.raises(BlockedAddress):
        fetch_text(private if path == "private" else f"{public}/redirect")
    assert hits == []


def test_connection_is_checked_even_if_the_url_check_passed(servers, monkeypatch):
    """A name can resolve to a public address first and a private one after."""
    _, private, hits = servers
    monkeypatch.setattr(public_web, "check_public_url", lambda url: None)
    with pytest.raises(BlockedAddress):
        fetch_text(private)
    assert hits == []


def test_proxy_only_reaches_public_servers(servers):
    public, private, hits = servers
    with public_only_proxy() as proxy, requests.Session() as session:
        session.trust_env = False
        session.proxies = {"http": proxy, "https": proxy}
        assert "public page" in session.get(public, timeout=5).text
        assert session.get(private, timeout=5).status_code == 502
        assert session.get(f"{public}/redirect", timeout=5).status_code == 502
        with pytest.raises(requests.exceptions.ProxyError):  # a CONNECT tunnel
            session.get(private.replace("http:", "https:"), timeout=5)
    assert hits == []


def test_browser_uses_the_proxy(servers, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    playwright = MagicMock()
    monkeypatch.setattr(sync_api, "sync_playwright", playwright)

    network.fetchHtmlWithJs(servers[0])

    launch = playwright.return_value.__enter__.return_value.chromium.launch
    assert launch.call_args.kwargs["proxy"]["server"].startswith("http://127.0.0.1:")
