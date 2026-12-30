"""Transport diagnostics survive webpage routes and path-specific presentation."""
from concurrent.futures import ThreadPoolExecutor
import socket
import ssl

import pytest
import requests
from urllib3 import exceptions as transport_errors

from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.utils.web_access_errors import request_access_failure


URL = 'https://example.org/source'
REFERENCE = {'title': 'Basic properties of granite', 'authors': ['Iegpi Institute'], 'cited_url': URL}


def dns_error():
    reason = transport_errors.NameResolutionError('example.org', None, socket.gaierror(-2, 'lookup failed'))
    return requests.exceptions.ConnectionError(transport_errors.MaxRetryError(None, URL, reason))


def refused_error():
    reason = transport_errors.NewConnectionError(None, 'Connection refused')
    return requests.exceptions.ConnectionError(transport_errors.MaxRetryError(None, URL, reason))


@pytest.fixture
def checker(monkeypatch):
    import refchecker.authenticated_browser as browser
    monkeypatch.setattr(browser, 'current_authenticated_browser_profile', lambda: None)
    return WebPageChecker(request_delay=0)


@pytest.mark.parametrize(('error', 'kind', 'message'), [
    (requests.exceptions.SSLError('[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate in certificate chain'),
     'certificate_error', 'certificate could not be verified'),
    (requests.exceptions.SSLError(transport_errors.SSLError(ssl.SSLCertVerificationError('expired'))),
     'certificate_error', 'certificate could not be verified'),
    (requests.exceptions.SSLError('TLS handshake failed'), 'tls_error', 'encrypted connection failed'),
    (requests.exceptions.ConnectTimeout('connect timeout'), 'timeout', 'took too long'),
    (requests.exceptions.ReadTimeout('read timeout'), 'timeout', 'took too long'),
    (requests.exceptions.ConnectionError(transport_errors.ReadTimeoutError(None, URL, 'read timeout')),
     'timeout', 'took too long'),
    (dns_error(), 'dns_error', 'domain name could not be resolved'),
    (refused_error(), 'connection_error', 'server was unreachable'),
    (requests.exceptions.ProxyError('credentials-secret'), 'proxy_error', 'network proxy failed'),
    (requests.exceptions.TooManyRedirects('loop'), 'redirect_error', 'redirected too many times'),
    (requests.exceptions.InvalidURL('bad URL'), 'invalid_url', 'cited URL is invalid'),
    (requests.exceptions.ChunkedEncodingError('incomplete'), 'response_error', 'incomplete or unreadable'),
    (requests.exceptions.ContentDecodingError('gzip'), 'response_error', 'incomplete or unreadable'),
    (requests.exceptions.RequestException('credentials-secret'), 'request_error', 'request failed'),
])
@pytest.mark.parametrize('entry_point', ['verify_reference', 'verify_raw_url_for_unverified_reference'])
def test_transport_failure_messages(checker, monkeypatch, error, kind, message, entry_point):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr('refchecker.checkers.webpage_checker.get_public_url', fail)
    data, findings, url = getattr(checker, entry_point)(REFERENCE)
    assert data is None
    assert url == URL
    assert findings[0]['verification_reason'] == 'url_access_failed'
    assert findings[0]['access_failure_type'] == kind
    assert message in findings[0]['error_details']
    assert 'credentials-secret' not in findings[0]['error_details']
    assert checker.check_unverified_url_reference(REFERENCE) == findings[0]['error_details']


@pytest.mark.parametrize(('status', 'kind', 'message'), [
    (401, 'authentication_required', 'requires authentication'),
    (404, 'not_found', 'Web page not found'),
    (410, 'not_found', 'has been removed'),
    (429, 'rate_limited', 'limiting requests'),
    (500, 'server_error', 'server error'),
    (503, 'server_error', 'server error'),
    (418, 'http_error', 'unexpected response'),
])
@pytest.mark.parametrize('entry_point', ['verify_reference', 'verify_raw_url_for_unverified_reference'])
def test_http_failure_messages(checker, monkeypatch, status, kind, message, entry_point):
    response = requests.Response()
    response.status_code = status
    response._content = b''
    response.url = URL
    monkeypatch.setattr('refchecker.checkers.webpage_checker.get_public_url', lambda *args, **kwargs: response)
    data, findings, _ = getattr(checker, entry_point)(REFERENCE)
    assert data is None
    assert findings[0]['http_status'] == status
    assert findings[0]['access_failure_type'] == kind
    assert message in (findings[0].get('error_details') or findings[0]['warning_details'])
    if status == 401:
        assert findings[0]['requires_authentication'] is True


def test_exception_chain_handles_cycles():
    error = requests.exceptions.ConnectionError('failure')
    error.__cause__ = error
    assert request_access_failure(error)['access_failure_type'] == 'connection_error'


@pytest.mark.usefixtures('isolated_proxy_environment')
def test_required_proxy_diagnostic_explains_why_page_access_was_refused(checker, monkeypatch):
    monkeypatch.setenv('https_proxy', 'http://user:fixture-token@proxy.example:8080')

    def unexpected_use(*args, **kwargs):
        pytest.fail('A proxy-required hop must not resolve or open a connection')

    monkeypatch.setattr(socket, 'getaddrinfo', unexpected_use)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', unexpected_use)

    data, findings, _ = checker.verify_reference(REFERENCE)
    assert data is None
    assert findings[0]['verification_reason'] == 'url_access_failed'
    assert findings[0]['access_failure_type'] == 'proxy_error'
    assert 'requires a network proxy' in findings[0]['error_details']
    assert 'fixture-token' not in findings[0]['error_details']


def test_success_after_failure_has_no_stale_diagnostic(checker, monkeypatch):
    response = requests.Response()
    response.status_code = 200
    response.url = URL
    response._content = b'<title>Basic properties of granite</title><p>Basic properties of granite.</p>'
    replies = iter([requests.exceptions.SSLError('CERTIFICATE_VERIFY_FAILED'), response])

    def fetch(*args, **kwargs):
        reply = next(replies)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    monkeypatch.setattr('refchecker.checkers.webpage_checker.get_public_url', fetch)
    assert checker.verify_reference(REFERENCE)[1][0]['access_failure_type'] == 'certificate_error'
    data, findings, _ = checker.verify_reference(REFERENCE)
    assert data is not None
    assert all('access_failure_type' not in finding for finding in findings)


def test_shared_checker_keeps_parallel_failure_reasons_separate(checker, monkeypatch):
    def fail(url, **kwargs):
        if url.endswith('/certificate'):
            raise requests.exceptions.SSLError('CERTIFICATE_VERIFY_FAILED')
        raise requests.exceptions.ReadTimeout('timeout')
    monkeypatch.setattr('refchecker.checkers.webpage_checker.get_public_url', fail)
    refs = [dict(REFERENCE, cited_url=URL + '/' + suffix) for suffix in ['certificate', 'timeout'] * 5]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(checker.verify_reference, refs))
    assert [findings[0]['access_failure_type'] for _, findings, _ in results] == ['certificate_error', 'timeout'] * 5


@pytest.mark.parametrize('failure', ['certificate', 'timeout', 401, 404, 503])
def test_cli_bulk_and_webui_preserve_same_diagnostics(monkeypatch, failure):
    from backend.refchecker_wrapper import ProgressRefChecker
    from backend.reference_result import project_verification_result
    from refchecker.core.refchecker import ArxivReferenceChecker

    def fetch(*args, **kwargs):
        if failure == 'certificate':
            raise requests.exceptions.SSLError('CERTIFICATE_VERIFY_FAILED')
        if failure == 'timeout':
            raise requests.exceptions.ConnectTimeout('timed out')
        response = requests.Response()
        response.status_code = failure
        response.url = URL
        response._content = b''
        return response
    monkeypatch.setattr('refchecker.checkers.webpage_checker.get_public_url', fetch)
    core = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    # CLI and bulk both enter verify_reference_standard; WebUI delegates there.
    findings, url, data = core.verify_reference_standard(None, dict(REFERENCE))
    wrapper = ProgressRefChecker.__new__(ProgressRefChecker)
    wrapper.checker = None
    web_data, web_findings, web_url = wrapper._verify_reference(dict(REFERENCE))
    assert (web_findings, web_url, web_data) == (findings, url, data)
    result = project_verification_result(REFERENCE, web_data, web_findings, web_url, enrich_enabled=False)
    displayed = result['warnings'] if failure == 401 else result['errors']
    assert displayed[0]['access_failure_type'] == findings[0]['access_failure_type']
    assert result['status'] == ('warning' if failure == 401 else 'unverified')
