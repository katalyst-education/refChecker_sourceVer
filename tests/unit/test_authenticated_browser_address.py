"""The signed-in browser opens only addresses that the ordinary fetch would open too."""
import socket

import pytest

from refchecker import authenticated_browser
from refchecker.checkers import webpage_checker
from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.utils import url_utils

pytestmark = pytest.mark.usefixtures('isolated_proxy_environment')

URL = 'https://public.example/record'
INTERNAL = 'http://intranet.example/record'
HTML = '<html><title>Synthetic Record</title><h1>Synthetic Record</h1></html>'


class FakeDriver:
    def __init__(self, final_url=None, html=HTML):
        self.final_url, self.page_source = final_url, html
        self.current_url, self.opened = '', []

    def get(self, url):
        self.opened.append(url)
        self.current_url = self.final_url or url


@pytest.fixture
def browse(monkeypatch, tmp_path):
    """Verify a reference in a signed-in browser; return the finding and what was opened."""
    def resolve(host, port, type=0):
        if host == 'unknown.example':
            raise socket.gaierror('synthetic lookup failure')
        address = '10.0.0.8' if host == 'intranet.example' else '8.8.8.8'
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, port))]

    monkeypatch.setattr(socket, 'getaddrinfo', resolve)

    def run(url, driver, *, signed_in=True):
        started, fetched = [], []

        def new_driver(key):
            started.append(key)
            if isinstance(driver, Exception):
                raise driver
            return driver

        def ordinary_fetch(target, **kwargs):
            fetched.append(target)
            return url_utils.get_public_url(target, **kwargs)

        manager = authenticated_browser.AuthenticatedBrowserManager(tmp_path)
        monkeypatch.setattr(manager, '_new_driver', new_driver)
        monkeypatch.setattr(manager, '_wait_for_dynamic_content', lambda driver: None)
        monkeypatch.setattr(authenticated_browser, 'get_authenticated_browser_manager', lambda: manager)
        monkeypatch.setattr(webpage_checker, 'get_public_url', ordinary_fetch)
        monkeypatch.setenv('REFCHECKER_AUTH_BROWSER_PROFILE', 'local-test' if signed_in else '')
        reference = {'title': 'Synthetic Record', 'authors': [], 'cited_url': url}
        return WebPageChecker(request_delay=0).verify_reference(reference), started, fetched
    return run


@pytest.mark.parametrize(('url', 'kind'), [
    (INTERNAL, 'invalid_url'),
    ('http://127.0.0.1/record', 'invalid_url'),
    ('http://user:synthetic@public.example/record', 'invalid_url'),
    ('https://unknown.example/record', 'dns_error'),
])
def test_refused_address_never_reaches_the_browser(browse, url, kind):
    driver = FakeDriver()
    result, started, fetched = browse(url, driver)
    assert (started, driver.opened) == ([], [])
    assert fetched == [], 'a refused address must not be tried again by the ordinary fetch'
    assert result[1][0]['verification_reason'] == 'url_access_failed'
    assert result[1][0]['access_failure_type'] == kind
    assert result == browse(url, driver, signed_in=False)[0]


def test_page_that_ends_at_an_internal_address_is_discarded(browse):
    driver = FakeDriver(final_url=INTERNAL)
    (data, findings, _), _, fetched = browse(URL, driver)
    assert driver.opened == [URL]
    assert (data, fetched) == (None, [])
    assert findings[0]['access_failure_type'] == 'redirect_error'
    assert 'internal sign-in page' in findings[0]['error_details']


@pytest.mark.parametrize('final_url', ['about:blank', 'chrome-error://chromewebdata/', 'data:text/html,x'])
def test_a_page_the_browser_could_not_open_does_not_blame_the_cited_address(browse, final_url):
    (data, findings, _), _, fetched = browse(URL, FakeDriver(final_url=final_url))
    assert (data, fetched) == (None, [])
    assert findings[0]['verification_reason'] == 'url_access_failed'
    assert 'the cited URL is invalid' not in findings[0]['error_details']


def test_oversized_browser_page_is_unreadable(browse, monkeypatch):
    monkeypatch.setattr(url_utils, 'MAX_WEBPAGE_BYTES', 1000)
    monkeypatch.setattr(authenticated_browser, 'MAX_WEBPAGE_BYTES', 1000, raising=False)
    (data, findings, _), _, fetched = browse(URL, FakeDriver(html=HTML + 'ä' * 600))
    assert (data, fetched) == (None, [])
    assert findings[0]['access_failure_type'] == 'response_error'


def test_public_page_is_read_in_the_browser_despite_a_required_proxy(browse, monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:8080')
    (data, findings, _), _, fetched = browse(URL, FakeDriver())
    assert (data['title'], findings, fetched) == ('Synthetic Record', [], [])


def test_unavailable_browser_still_falls_back_to_the_ordinary_fetch(browse, monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:8080')  # ends the fetch before any connection
    unavailable = authenticated_browser.AuthenticatedBrowserUnavailable('no Chrome')
    (_, findings, _), started, fetched = browse(URL, unavailable)
    assert (started, fetched) == (['local-test'], [URL])
    assert findings[0]['access_failure_type'] == 'proxy_error'


@pytest.mark.parametrize('final_url', [None, INTERNAL])
def test_fetch_itself_refuses_with_a_value_error(browse, tmp_path, monkeypatch, final_url):
    """Callers other than the web page checker, such as the sign-in check, rely on this type."""
    manager = authenticated_browser.AuthenticatedBrowserManager(tmp_path)
    monkeypatch.setattr(manager, '_new_driver', lambda key: FakeDriver(final_url=final_url))
    with pytest.raises(ValueError, match='non-public address'):
        manager.fetch('local-test', URL if final_url else INTERNAL)


def test_sign_in_page_opens_without_a_check_of_its_own(browse, tmp_path, monkeypatch):
    """The API validates that address; the user, not a citation, chooses it."""
    driver = FakeDriver()
    manager = authenticated_browser.AuthenticatedBrowserManager(tmp_path)
    monkeypatch.setattr(manager, '_new_driver', lambda key: driver)
    manager.open_login('local-test', INTERNAL)
    assert driver.opened == [INTERNAL]
