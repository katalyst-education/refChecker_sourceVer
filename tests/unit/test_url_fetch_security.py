import os
import socket
import sys
from io import BytesIO

import pytest
import requests
import urllib3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from refchecker.utils import url_utils


@pytest.fixture(autouse=True)
def _isolate_proxy_environment(monkeypatch):
    for scheme in ('http', 'https', 'all', 'no'):
        variable = f'{scheme}_proxy'
        monkeypatch.delenv(variable, raising=False)
        monkeypatch.delenv(variable.upper(), raising=False)


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_public_fetch_uses_validated_address_and_original_authority(monkeypatch, scheme):
    lookups = []

    def fake_getaddrinfo(host, port, type=0):
        lookups.append((host, port))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]

    def fake_urlopen(pool, method, url, *, headers, **kwargs):
        assert (pool.host, pool.port) == ("8.8.8.8", 8443)
        assert (method, url, headers["Host"]) == ("GET", "/paper", "public.example:8443")
        if scheme == "https":
            conn = pool._new_conn()
            assert conn.server_hostname == conn.assert_hostname == "public.example"
            assert conn.cert_reqs == "CERT_REQUIRED"
        return urllib3.response.HTTPResponse(body=BytesIO(b"paper"), status=200, preload_content=False)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)
    response = url_utils.get_public_url(f"{scheme}://public.example:8443/paper", headers={"host": "other.example"})
    assert response.content == b"paper"
    assert lookups == [("public.example", 8443)]


@pytest.mark.parametrize("variable", ["REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"])
def test_pinned_tls_keeps_explicit_ca_bundle_without_environment_proxy(monkeypatch, tmp_path, variable):
    bundle = tmp_path / "ca-stub.pem"
    bundle.touch()  # The fake pool records the path without reading a certificate.
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.setenv(variable, str(bundle))
    monkeypatch.setattr(url_utils, "_resolve_remote_fetch_addresses", lambda url: ["192.0.2.1"])

    def fake_urlopen(pool, *_args, **_kwargs):
        conn = pool._new_conn()
        assert conn.host == "192.0.2.1"
        assert conn.server_hostname == conn.assert_hostname == "public.example"
        assert conn.cert_reqs == "CERT_REQUIRED"
        assert conn.ca_certs == str(bundle)
        return urllib3.response.HTTPResponse(body=BytesIO(b"page"), status=200, preload_content=False)

    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)
    assert url_utils.get_public_url("https://public.example/article").content == b"page"


@pytest.mark.parametrize(('url', 'proxy_variable', 'no_proxy'), [
    ('http://public.example/article', 'http_proxy', ''),
    ('https://public.example/article', 'HTTPS_PROXY', ''),
    ('https://public.example/article', 'ALL_PROXY', ''),
    ('https://bücher.example/article', 'HTTPS_PROXY', 'bücher.example'),
])
def test_required_proxy_refuses_pinned_fetch_before_dns_or_send(monkeypatch, url, proxy_variable, no_proxy):
    proxy = 'http://user:fixture-token@proxy.example:8080'
    monkeypatch.setenv(proxy_variable, proxy)
    monkeypatch.setenv('no_proxy', no_proxy)

    def unexpected_use(*args, **kwargs):
        pytest.fail('A proxy-required hop must not resolve or open a connection')

    monkeypatch.setattr(socket, 'getaddrinfo', unexpected_use)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', unexpected_use)

    with pytest.raises(requests.exceptions.RequestException, match='requires a network proxy') as caught:
        url_utils.get_public_url(url)
    assert 'fixture-token' not in str(caught.value)


def test_no_proxy_exempts_only_the_matching_hop(monkeypatch):
    start = 'https://direct.example/article'
    redirect = 'https://proxied.example/paper'
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:8080')
    monkeypatch.setenv('NO_PROXY', 'direct.example')
    lookups, seen_urls = [], []

    def fake_resolve(url):
        lookups.append(url)
        return ['192.0.2.1']

    monkeypatch.setattr(url_utils, '_resolve_remote_fetch_addresses', fake_resolve)
    monkeypatch.setattr(
        requests, 'Session',
        lambda: _FakeSession([_FakeResponse(status_code=302, headers={'location': redirect})], seen_urls),
    )

    with pytest.raises(requests.exceptions.RequestException, match='requires a network proxy'):
        url_utils.get_public_url(start)
    assert lookups == seen_urls == [start]


def test_pdf_download_does_not_retry_or_try_another_candidate_after_proxy_refusal(monkeypatch):
    start = 'https://openreview.net/forum?id=fixture'
    candidate = 'https://openreview.net/pdf?id=fixture'
    redirect = 'https://proxied.example/paper'
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:8080')
    monkeypatch.setenv('NO_PROXY', 'openreview.net')
    lookups, seen_urls = [], []

    def fake_resolve(url):
        lookups.append(url)
        return ['192.0.2.1']

    monkeypatch.setattr(url_utils, '_resolve_remote_fetch_addresses', fake_resolve)
    monkeypatch.setattr(
        requests, 'Session',
        lambda: _FakeSession([_FakeResponse(status_code=302, headers={'location': redirect})], seen_urls),
    )

    with pytest.raises(requests.exceptions.RequestException, match='requires a network proxy'):
        url_utils.download_pdf_bytes(start)
    assert lookups == seen_urls == [candidate]


class _FakeResponse:
    def __init__(self, status_code=200, headers=None, content=b'%PDF-1.4 test'):
        self.status_code = status_code
        self.headers = headers or {'content-type': 'application/pdf'}
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"status={self.status_code}")


class _FakeSession:
    def __init__(self, responses, seen_urls):
        self._responses = list(responses)
        self._seen_urls = seen_urls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def mount(self, prefix, adapter):
        pass

    def get(self, url, **kwargs):
        self._seen_urls.append(url)
        if not self._responses:
            raise AssertionError("No fake responses left")
        return self._responses.pop(0)


def test_validate_remote_fetch_url_rejects_private_ip():
    with pytest.raises(ValueError, match="non-public address"):
        url_utils.validate_remote_fetch_url("http://127.0.0.1/secret.pdf")


def test_nat64_ip_classification_checks_embedded_ipv4():
    with pytest.raises(ValueError, match="non-public address"):
        url_utils._ensure_public_ip("64:ff9b::a00:1")
    url_utils._ensure_public_ip("64:ff9b::808:808")


@pytest.mark.parametrize("status", [302, 307, 304])
def test_public_fetch_rejects_a_3xx_response_without_location(monkeypatch, status):
    fake = _FakeResponse(status_code=status)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 443))])
    monkeypatch.setattr(requests, "Session", lambda: _FakeSession([fake], []))
    with pytest.raises(requests.HTTPError, match="Location"):
        url_utils.get_public_url("https://public.example/paper")


def test_validate_remote_fetch_url_rejects_private_dns_resolution(monkeypatch):
    def fake_getaddrinfo(host, port, type=0):
        assert host == "evil.example"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.8', port))]

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)

    with pytest.raises(ValueError, match="non-public address"):
        url_utils.validate_remote_fetch_url("https://evil.example/paper.pdf")


def test_download_pdf_bytes_blocks_redirect_to_private_host(monkeypatch):
    seen_urls = []

    def fake_getaddrinfo(host, port, type=0):
        if host == 'public.example':
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]
        if host == '127.0.0.1':
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))]
        raise AssertionError(f"unexpected host {host}")

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(
        url_utils.requests,
        'Session',
        lambda: _FakeSession([
            _FakeResponse(status_code=302, headers={'location': 'http://127.0.0.1/private.pdf'}),
        ], seen_urls),
    )

    with pytest.raises(ValueError, match="non-public address"):
        url_utils.download_pdf_bytes("https://public.example/start.pdf")

    assert seen_urls == ["https://public.example/start.pdf"]


def test_download_pdf_bytes_allows_public_pdf(monkeypatch):
    seen_urls = []

    def fake_getaddrinfo(host, port, type=0):
        assert host == 'public.example'
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(
        url_utils.requests,
        'Session',
        lambda: _FakeSession([
            _FakeResponse(content=b'pdf-bytes'),
        ], seen_urls),
    )

    content = url_utils.download_pdf_bytes("https://public.example/paper.pdf")

    assert content == b'pdf-bytes'
    assert seen_urls == ["https://public.example/paper.pdf"]


def test_get_public_url_blocks_redirect_to_metadata_service(monkeypatch):
    seen_urls = []

    def fake_getaddrinfo(host, port, type=0):
        assert host == 'public.example'
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(
        url_utils.requests,
        'Session',
        lambda: _FakeSession([
            _FakeResponse(status_code=301, headers={'location': '/moved'}),
            _FakeResponse(status_code=302, headers={'location': 'http://169.254.169.254/latest/meta-data/'}),
        ], seen_urls),
    )

    with pytest.raises(ValueError, match="non-public address"):
        url_utils.get_public_url("https://public.example/article")

    assert seen_urls == ["https://public.example/article", "https://public.example/moved"]


def test_html_article_fetch_refuses_redirect_to_internal_address(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from backend import refchecker_wrapper as wrapper
    from backend.check_failures import SourceUnavailableError

    seen_urls = []

    def fake_getaddrinfo(host, port, type=0):
        assert host == 'public.example'
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]

    def unvalidated_get(url, **kwargs):
        raise AssertionError(f"unvalidated fetch of {url} with {kwargs.get('allow_redirects')}")

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(requests, 'get', unvalidated_get)
    monkeypatch.setattr(
        url_utils.requests,
        'Session',
        lambda: _FakeSession([
            _FakeResponse(status_code=302, headers={'location': 'http://127.0.0.1/internal'}),
        ], seen_urls),
    )
    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = None
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()

    with pytest.raises(SourceUnavailableError, match="non-public address"):
        asyncio.run(checker.check_paper("https://public.example/article", "url"))

    assert seen_urls == ["https://public.example/article"]



def test_body_pdf_download_refuses_redirect_to_internal_address(monkeypatch, tmp_path):
    import asyncio

    from backend import refchecker_wrapper as wrapper

    seen_urls = []

    def fake_getaddrinfo(host, port, type=0):
        assert host == 'public.example'
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]

    def unvalidated_get(url, **kwargs):
        raise AssertionError(f"unvalidated fetch of {url}")

    monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(requests, 'get', unvalidated_get)
    monkeypatch.setattr(
        url_utils.requests,
        'Session',
        lambda: _FakeSession([
            _FakeResponse(status_code=307, headers={'location': 'http://169.254.169.254/paper.pdf'}),
            _FakeResponse(content=b'%PDF-1.4 secret'),
        ], seen_urls),
    )
    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.cache_dir = str(tmp_path)

    assert asyncio.run(checker._download_and_extract_pdf_body("https://public.example/paper.pdf")) == ""
    assert seen_urls == ["https://public.example/paper.pdf"]


# ---- fallback to the other addresses of the same lookup -----------------------

def _answers(*addresses):
    return lambda host, port, type=0: [(0, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]


def _unreachable(pool, url):
    reason = urllib3.exceptions.NewConnectionError(pool, "Network is unreachable")
    return urllib3.exceptions.MaxRetryError(pool, url, reason)


def _ok(body=b"paper", status=200, headers=None):
    return urllib3.response.HTTPResponse(body=BytesIO(body), status=status, headers=headers, preload_content=False)


@pytest.mark.parametrize(('entry', 'location', 'content_type', 'warns'), [
    ('/landing', '/published.PDF', 'application/octet-stream', False),
    ('/landing.pdf', '/download', 'application/octet-stream', True),
    ('/landing.pdf', '/download', None, True),
])
def test_pdf_bytes_with_non_pdf_content_type_use_the_final_url(
    monkeypatch, caplog, entry, location, content_type, warns,
):
    data = b'%PDF-1.4 fixture'
    paths = []

    def fake_urlopen(pool, method, url, **kwargs):
        paths.append(url)
        if url == entry:
            return _ok(status=302, headers={'location': location})
        assert url == location
        headers = {'Content-Type': content_type} if content_type else {}
        return _ok(data, headers=headers)

    monkeypatch.setattr(socket, 'getaddrinfo', _answers('8.8.8.8'))
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, 'urlopen', fake_urlopen)

    assert url_utils.download_pdf_bytes('https://public.example' + entry) == data
    assert paths == [entry, location]
    assert ('URL might not be a PDF' in caplog.text) is warns


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_public_fetch_falls_back_to_the_next_validated_address_without_a_new_lookup(monkeypatch, scheme):
    answers = {"public.example": ("2001:4860:4860::8888", "8.8.8.8"), "other.example": ("1.1.1.1", "1.0.0.1")}
    lookups, attempts = [], []

    def fake_getaddrinfo(host, port, type=0):
        lookups.append(host)
        return _answers(*answers[host])(host, port)

    def fake_urlopen(pool, method, url, *, headers, **kwargs):
        attempts.append((pool.host.strip("[]"), headers["Host"]))
        if scheme == "https":
            conn = pool._new_conn()
            authority = headers["Host"]
            assert conn.server_hostname == conn.assert_hostname == authority
            assert conn.cert_reqs == "CERT_REQUIRED"
        if pool.host.strip("[]") == "2001:4860:4860::8888":
            raise _unreachable(pool, url)
        if headers["Host"] == "public.example":
            return _ok(status=302, headers={"location": f"{scheme}://other.example/final"})
        return _ok()

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)

    response = url_utils.get_public_url(f"{scheme}://public.example/paper")

    assert response.content == b"paper"
    assert attempts == [
        ("2001:4860:4860::8888", "public.example"), ("8.8.8.8", "public.example"), ("1.1.1.1", "other.example"),
    ]
    assert lookups == ["public.example", "other.example"], "exactly one lookup per hop"


def test_public_fetch_reports_the_connection_error_when_every_address_fails(monkeypatch):
    lookups, attempts = [], []

    def fake_getaddrinfo(host, port, type=0):
        lookups.append(host)
        return _answers("8.8.8.8", "8.8.4.4")(host, port)

    def fake_urlopen(pool, method, url, **kwargs):
        attempts.append(pool.host)
        raise _unreachable(pool, url)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)

    with pytest.raises(requests.exceptions.ConnectionError):
        url_utils.get_public_url("https://public.example/paper")
    assert (lookups, attempts) == (["public.example"], ["8.8.8.8", "8.8.4.4"])


def test_public_fetch_does_not_connect_when_any_fallback_address_is_private(monkeypatch):
    attempts = []
    monkeypatch.setattr(socket, "getaddrinfo", _answers("8.8.8.8", "10.0.0.5"))
    monkeypatch.setattr(
        urllib3.connectionpool.HTTPConnectionPool, "urlopen", lambda pool, *a, **k: attempts.append(pool.host),
    )

    with pytest.raises(ValueError, match="non-public address"):
        url_utils.get_public_url("https://public.example/paper")
    assert attempts == []


@pytest.mark.parametrize("failure", ["tls", "established_then_lost"])
def test_public_fetch_only_falls_back_when_no_connection_was_established(monkeypatch, failure):
    attempts = []

    def fake_urlopen(pool, method, url, **kwargs):
        attempts.append(pool.host)
        if failure == "tls":
            raise urllib3.exceptions.MaxRetryError(pool, url, urllib3.exceptions.SSLError("certificate mismatch"))
        raise urllib3.exceptions.ProtocolError("Connection aborted")

    monkeypatch.setattr(socket, "getaddrinfo", _answers("8.8.8.8", "8.8.4.4"))
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)

    with pytest.raises(requests.exceptions.ConnectionError):
        url_utils.get_public_url("https://public.example/paper")
    assert attempts == ["8.8.8.8"]


@pytest.mark.parametrize("succeeds", [False, True])
def test_public_fetch_reserves_connect_budget_for_fallback_addresses(monkeypatch, succeeds):
    from io import BytesIO
    from types import SimpleNamespace

    now = [100.0]
    budgets = []
    lookups = []
    addresses = ["192.0.2.1", "192.0.2.2", "192.0.2.3"]

    def fake_resolve(url):
        lookups.append(url)
        return addresses

    def fake_urlopen(pool, method, url, *, timeout, **kwargs):
        budgets.append((pool.host, round(timeout.connect_timeout, 3), timeout.read_timeout))
        if pool.host == addresses[1]:
            if succeeds:
                return urllib3.response.HTTPResponse(body=BytesIO(b"ok"), status=200, preload_content=False)
            now[0] += 1  # A fast refusal leaves extra budget for the last address.
        else:
            now[0] += timeout.connect_timeout
            reason = urllib3.exceptions.ConnectTimeoutError("stub connect timed out")
            raise urllib3.exceptions.MaxRetryError(pool, url, reason)
        raise _unreachable(pool, url)

    monkeypatch.setattr(url_utils, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(url_utils, "_resolve_remote_fetch_addresses", fake_resolve)
    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen)

    target = "https://public.example/paper"
    if succeeds:
        assert url_utils.get_public_url(target, timeout=(12, 60)).content == b"ok"
        assert budgets == [(addresses[0], 4, 60), (addresses[1], 4, 60)]
    else:
        with pytest.raises(requests.exceptions.ConnectTimeout):
            url_utils.get_public_url(target, timeout=(12, 60))
        assert budgets == [(addresses[0], 4, 60), (addresses[1], 4, 60), (addresses[2], 7, 60)]
        assert now[0] == 112
    assert lookups == [target]
