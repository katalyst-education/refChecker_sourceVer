"""Fetched bodies are read piecewise and stop at a limit; every host and body here is synthetic."""
import gzip
import http.client
import io
import json
import socket
import threading
import time
import tracemalloc
import zlib
from types import SimpleNamespace

import pytest
import requests
import urllib3

from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.utils import url_utils

pytestmark = pytest.mark.usefixtures('isolated_proxy_environment')

MIB = 1024 * 1024
URL = 'https://public.example/guide'
REFERENCE = {'title': 'Synthetic Guide', 'authors': ['Ana Example'], 'cited_url': URL}
HTML = b'<html><title>Synthetic Guide</title><h1>Synthetic Guide</h1>'


class CountingBody(io.RawIOBase):
    """``head`` followed by filler up to ``total`` bytes, made on demand and counted."""

    def __init__(self, head, total=0):
        self.head, self.total, self.sent = head, max(total, len(head)), 0

    def readable(self):
        return True

    def readinto(self, buffer):
        count = min(len(buffer), self.total - self.sent)
        piece = self.head[self.sent:self.sent + count]
        buffer[:count] = piece + b' ' * (count - len(piece))
        self.sent += count
        return count


@pytest.fixture
def serve(monkeypatch):
    """Answer successive requests with (status, headers, body)."""
    monkeypatch.delenv('REFCHECKER_AUTH_BROWSER_PROFILE', raising=False)
    monkeypatch.setattr(url_utils, '_resolve_remote_fetch_addresses', lambda url: ['192.0.2.1'])

    def install(*answers):
        queue, requested = list(answers), []

        def urlopen(pool, method, url, **kwargs):
            requested.append(url)
            status, headers, body = queue.pop(0)
            return urllib3.response.HTTPResponse(body=body, status=status, headers=headers, preload_content=False)

        monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, 'urlopen', urlopen)
        return requested
    return install


@pytest.mark.parametrize('entry_point', ['verify_reference', 'verify_raw_url_for_unverified_reference'])
def test_oversized_page_is_reported_as_unreadable(serve, entry_point):
    body = CountingBody(HTML, 14 * MIB)
    serve((200, {'content-type': 'text/html'}, body))
    data, findings, url = getattr(WebPageChecker(request_delay=0), entry_point)(REFERENCE)
    assert (data, url) == (None, URL)
    assert findings[0]['verification_reason'] == 'url_access_failed'
    assert findings[0]['access_failure_type'] == 'response_error'
    assert 'too large' in findings[0]['error_details']
    assert body.sent <= 10 * MIB + 64 * 1024
    assert body.closed


def test_page_below_the_limit_is_still_read_completely(serve):
    body = CountingBody(HTML, 9 * MIB)
    serve((200, {'content-type': 'text/html'}, body))
    assert len(url_utils.get_public_url(URL).content) == body.sent == 9 * MIB


@pytest.mark.parametrize(('encoding', 'compress'), [('gzip', gzip.compress), ('deflate', zlib.compress)])
def test_limit_counts_the_decompressed_size(serve, encoding, compress):
    payload = compress(HTML + b' ' * (48 * MIB))
    assert len(payload) < MIB
    serve((200, {'content-type': 'text/html', 'content-encoding': encoding}, io.BytesIO(payload)))
    tracemalloc.start()
    try:
        with pytest.raises(requests.exceptions.RequestException, match='too large'):
            url_utils.get_public_url(URL)
        assert tracemalloc.get_traced_memory()[1] < 24 * MIB
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize('blank', [2000, 20 * 1024, 12 * MIB])
def test_a_page_labelled_as_pdf_behind_white_space_keeps_the_page_limit(serve, blank):
    body = CountingBody(b' ' * blank + HTML, 14 * MIB)
    serve((200, {'content-type': 'application/pdf'}, body))
    with pytest.raises(requests.exceptions.RequestException, match='too large'):
        url_utils.get_public_url(URL)
    assert body.sent <= 10 * MIB + 64 * 1024


@pytest.mark.parametrize('budget, read_seconds', [(0, 60), (45, 60), (600.0, 600)])
def test_a_download_reads_no_longer_than_its_budget_or_a_minute(serve, monkeypatch, budget, read_seconds):
    limits = []
    read_limited = url_utils._read_limited
    monkeypatch.setattr(url_utils, '_read_limited', lambda response, **kwargs: (
        limits.append(kwargs['max_read_seconds']), read_limited(response, **kwargs)))
    serve((200, {'content-type': 'application/pdf'}, CountingBody(b'%PDF-1.7 synthetic')))
    url_utils.download_pdf_bytes(URL, max_retry_seconds=budget)
    assert limits == [pytest.approx(read_seconds, abs=1)]


def test_a_request_to_stop_is_not_reported_as_a_timeout(serve):
    class Stopped(CountingBody):
        def readinto(self, buffer):
            time.sleep(0.2)
            raise KeyboardInterrupt

    body = Stopped(HTML)
    serve((200, {'content-type': 'text/html'}, body))
    with pytest.raises(KeyboardInterrupt):
        url_utils.get_public_url(URL, max_read_seconds=0.05)
    assert body.closed


def test_declared_length_stops_the_fetch_early(serve):
    body = CountingBody(HTML, 14 * MIB)
    serve((200, {'content-type': 'text/html', 'content-length': str(14 * MIB)}, body))
    with pytest.raises(requests.exceptions.RequestException, match='too large'):
        url_utils.get_public_url(URL)
    assert body.sent <= 64 * 1024


@pytest.mark.parametrize(('content_type', 'head'), [
    ('application/pdf', b'%PDF-1.7 synthetic'),
    ('application/octet-stream', b'%PDF-1.7 synthetic'),
    ('text/html', b' \r\n%PDF-1.7 synthetic'),
    ('application/pdf; charset=binary', b'synthetic preamble %PDF-1.7'),
])
@pytest.mark.parametrize('total', [2 * MIB, 160 * MIB])
def test_cited_pdf_is_recognized_from_its_first_bytes(serve, content_type, head, total):
    body = CountingBody(head, total)
    serve((200, {'content-type': content_type, 'content-length': str(total)}, body))
    data, findings, url = WebPageChecker(request_delay=0).verify_reference(REFERENCE)
    assert (findings, url) == ([], URL)
    assert data['_matched_database'] == 'PDF Document'
    assert data['web_metadata'] == {
        'content_type': content_type, 'content_length': str(total), 'final_url': URL, 'status_code': 200,
    }
    assert body.sent <= 64 * 1024


def test_html_labelled_as_pdf_is_still_read_as_a_page(serve):
    body = CountingBody(b'\n' + HTML, 2 * MIB)
    serve((200, {'content-type': 'application/pdf'}, body))
    data, _, _ = WebPageChecker(request_delay=0).verify_reference(REFERENCE)
    assert (data['_matched_database'], body.sent) == ('Web Page', 2 * MIB)


def test_redirect_body_is_not_read(serve):
    moved = CountingBody(b'moved', 14 * MIB)
    requested = serve((302, {'location': '/final'}, moved), (200, {'content-type': 'text/html'}, CountingBody(HTML)))
    response = url_utils.get_public_url(URL)
    assert (response.content, response.url) == (HTML, 'https://public.example/final')
    assert requested == ['/guide', '/final']
    assert moved.sent == 0 and moved.closed


@pytest.mark.parametrize(('status', 'kind'), [(404, 'not_found'), (503, 'server_error')])
def test_oversized_error_body_keeps_the_status_finding(serve, status, kind):
    body = CountingBody(HTML, 14 * MIB)
    serve((status, {'content-type': 'text/html'}, body))
    _, findings, _ = WebPageChecker(request_delay=0).verify_reference(REFERENCE)
    assert (findings[0]['access_failure_type'], findings[0]['http_status']) == (kind, status)
    assert body.sent <= 10 * MIB + 64 * 1024


def test_returned_response_stays_usable(serve):
    document = {'title': 'Größe'}
    payload = gzip.compress(json.dumps(document, ensure_ascii=False).encode('utf-8'))
    serve((200, {'content-type': 'application/json; charset=utf-8', 'content-encoding': 'gzip'}, io.BytesIO(payload)))
    response = url_utils.get_public_url(URL)
    for _ in range(2):
        assert response.json() == document
        assert response.text == response.content.decode('utf-8') == json.dumps(document, ensure_ascii=False)
    assert b''.join(response.iter_content(7)) == response.content
    assert (response.encoding, response.status_code, response.url) == ('utf-8', 200, URL)
    assert response.headers['Content-Type'].startswith('application/json')


def test_pdf_download_has_its_own_higher_limit(serve, monkeypatch):
    monkeypatch.setattr(url_utils, 'MAX_PDF_BYTES', 20 * MIB, raising=False)
    monkeypatch.setattr(time, 'sleep', lambda seconds: pytest.fail('an oversized PDF must not be retried'))
    serve((200, {'content-type': 'application/pdf'}, CountingBody(b'%PDF-1.7', 12 * MIB)))
    assert len(url_utils.download_pdf_bytes(URL)) == 12 * MIB

    body = CountingBody(b'%PDF-1.7', 28 * MIB)
    requested = serve((200, {'content-type': 'application/pdf'}, body))
    with pytest.raises(requests.exceptions.RequestException, match='too large'):
        url_utils.download_pdf_bytes(URL)
    assert len(requested) == 1
    assert body.sent <= 20 * MIB + 64 * 1024


def test_default_limit_follows_the_kind_of_document(serve):
    """Callers that name no limit fetch both articles and PDFs."""
    serve((200, {'content-type': 'application/pdf'}, CountingBody(b'%PDF-1.7', 12 * MIB)))
    assert len(url_utils.get_public_url(URL).content) == 12 * MIB


@pytest.mark.parametrize('framing', [b'Content-Length: 100000', b'Transfer-Encoding: chunked'])
def test_trickling_body_ends_at_the_read_deadline(monkeypatch, framing):
    monkeypatch.setattr(url_utils, '_resolve_remote_fetch_addresses', lambda url: ['192.0.2.1'])
    server, client = socket.socketpair()
    client.settimeout(5)
    server.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n' + framing + b'\r\n\r\n')
    done = threading.Event()

    def trickle():
        try:
            for _ in range(100):  # A regression ends after ten seconds instead of hanging.
                server.sendall(b' ' if framing.startswith(b'Content') else b'1\r\n \r\n')
                if done.wait(0.1):
                    break
        except OSError:
            pass
        server.close()

    def urlopen(pool, method, url, **kwargs):
        answer = http.client.HTTPResponse(client, method='GET')
        answer.begin()
        return urllib3.response.HTTPResponse(
            body=answer, status=answer.status, headers=dict(answer.getheaders()), preload_content=False,
            original_response=answer, sock_shutdown=client.shutdown, connection=SimpleNamespace(close=client.close),
        )

    monkeypatch.setattr(urllib3.connectionpool.HTTPConnectionPool, 'urlopen', urlopen)
    sender = threading.Thread(target=trickle)
    sender.start()
    started = time.monotonic()
    try:
        with pytest.raises(requests.exceptions.Timeout):
            url_utils.get_public_url(URL, max_read_seconds=0.5)
        assert time.monotonic() - started < 4
    finally:
        done.set()
        sender.join()
        client.close()
