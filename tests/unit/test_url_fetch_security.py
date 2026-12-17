import os
import socket
import sys
from io import BytesIO

import pytest
import requests
import urllib3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from refchecker.utils import url_utils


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
    monkeypatch.setenv("no_proxy", "")
    monkeypatch.setenv(f"{scheme}_proxy", "http://proxy.example:8080")
    response = url_utils.get_public_url(f"{scheme}://public.example:8443/paper", headers={"host": "other.example"})
    assert response.content == b"paper"
    assert lookups == [("public.example", 8443)]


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
