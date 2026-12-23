"""Without accounts, only the own web UI and local tools may use the server."""

import asyncio
import json

import pytest

from backend import auth, main

SITE_REFUSED = 'Request from another website refused.'
HOST_REFUSED = 'This host name is not allowed. Add it to REFCHECKER_ALLOWED_HOSTS.'
LOCAL = '127.0.0.1:8000'


@pytest.fixture(autouse=True)
def single_user(monkeypatch):
    monkeypatch.delenv('REFCHECKER_MULTIUSER', raising=False)
    monkeypatch.setattr(auth, 'MULTIUSER_MODE', False)


def _send(headers, *, method='POST', path='/api/cancel/none', kind='http', app=None):
    """Send exactly these headers, which no HTTP client would allow; return (status, headers, text)."""
    sent = []
    incoming = [{'type': 'http.request', 'body': b''}] if kind == 'http' else [
        {'type': 'websocket.connect'}, {'type': 'websocket.disconnect', 'code': 1000}]

    async def receive():
        return incoming.pop(0) if incoming else {'type': 'http.disconnect'}

    async def send(message):
        sent.append(message)

    scope = {
        'type': kind, 'path': path, 'raw_path': path.encode(), 'root_path': '', 'query_string': b'',
        'headers': [(name.encode(), value.encode('latin-1')) for name, value in headers],
        'scheme': 'http' if kind == 'http' else 'ws', 'server': ('127.0.0.1', 8000), 'client': ('127.0.0.1', 5),
        'http_version': '1.1', 'subprotocols': [], 'state': {},
    }
    if kind == 'http':
        scope['method'] = method
    asyncio.run((app or main.app)(scope, receive, send))
    if kind == 'websocket':
        return sent[0]['type'], {}, sent[0].get('reason', '')
    body = b''.join(message.get('body', b'') for message in sent[1:]).decode()
    return sent[0]['status'], {name.decode(): value.decode() for name, value in sent[0]['headers']}, body


def _post(host=LOCAL, **headers):
    return _send([('host', host), *((name.replace('_', '-'), value) for name, value in headers.items())])


def _connect(host=LOCAL, **headers):
    return _send([('host', host), *headers.items()], path='/api/ws/none', kind='websocket')


REACHED = 404  # the cancel route ran and knows no such check

OWN_ORIGINS = [
    (LOCAL, 'http://127.0.0.1:8000'),
    ('localhost:8000', 'http://localhost:8000'),
    ('LOCALHOST.:8000', 'http://localhost.:8000'),
    ('192.168.1.20:8000', 'http://192.168.1.20:8000'),
    ('[::1]:8000', 'http://[::1]:8000'),
    ('localhost', 'http://localhost'),
    ('localhost:80', 'http://localhost'),
    ('localhost', 'https://localhost'),            # TLS ends at a reverse proxy
    (LOCAL, 'http://localhost:5173'),              # development address of the CORS list
]
FOREIGN_ORIGINS = [
    'http://evil.example', 'https://evil.example', 'null', '', 'http://127.0.0.1:9000', 'http://127.0.0.1',
    'http://localhost:8000.evil.example', 'http://127.0.0.1:8000@evil.example', 'http://evil.example/127.0.0.1:8000',
    'file://127.0.0.1:8000', 'chrome-extension://127.0.0.1:8000', '127.0.0.1:8000',
]


@pytest.mark.parametrize('host, origin', OWN_ORIGINS)
def test_the_own_web_ui_may_change_things_and_follow_progress(host, origin):
    assert _post(host, origin=origin)[0] == REACHED
    assert _connect(host, origin=origin)[0] == 'websocket.accept'


@pytest.mark.parametrize('origin', FOREIGN_ORIGINS)
def test_another_website_may_not(origin):
    status, _, body = _post(origin=origin, content_type='application/x-www-form-urlencoded')
    assert status == 403 and SITE_REFUSED in body
    assert _connect(origin=origin) == ('websocket.close', {}, SITE_REFUSED)


@pytest.mark.parametrize('method', ['POST', 'PUT', 'PATCH', 'DELETE', 'get', 'UNKNOWN'])
def test_every_method_that_may_change_something_is_checked(method):
    assert _send([('host', LOCAL), ('origin', 'http://evil.example')], method=method)[0] == 403


@pytest.mark.parametrize('method', ['GET', 'HEAD'])
@pytest.mark.parametrize('headers, allowed', [
    ({}, True), ({'sec-fetch-site': 'none'}, True), ({'sec-fetch-site': 'same-origin'}, True),
    ({'origin': 'http://127.0.0.1:8000'}, True), ({'origin': 'http://localhost:5173', 'sec-fetch-site': 'same-site'}, True),
    ({'sec-fetch-site': 'cross-site'}, False), ({'sec-fetch-site': 'same-site'}, False), ({'origin': 'http://evil.example'}, False),
])
def test_reading_the_api_may_start_something_so_another_website_may_not(method, headers, allowed):
    """A preview is rendered and an open retraction check starts when it is read."""
    status, _, body = _send([('host', LOCAL), *headers.items()], method=method, path='/api/health')
    assert (status != 403) == allowed
    assert allowed or method == 'HEAD' or SITE_REFUSED in body


@pytest.mark.parametrize('path', ['/', '/check/12', '/help'])
def test_another_website_may_link_to_a_page(path):
    assert _send([('host', LOCAL), ('sec-fetch-site', 'cross-site')], method='GET', path=path)[0] == 200


def test_two_origins_are_refused():
    own = ('origin', 'http://127.0.0.1:8000')
    assert _send([('host', LOCAL), own, ('origin', 'http://evil.example')])[0] == 403


@pytest.mark.parametrize('site, status', [
    (None, REACHED), ('none', REACHED), ('same-origin', REACHED), ('cross-site', 403), ('same-site', 403),
])
def test_without_an_origin_the_fetch_site_decides(site, status):
    assert _post(**({'sec_fetch_site': site} if site else {}))[0] == status


@pytest.mark.parametrize('host', [
    'localhost', 'localhost:8000', 'app.localhost:8000', 'LocalHost.', '127.0.0.1', '0.0.0.0:8000',
    '192.168.1.20:8000', '[::1]', '[::1]:8000', '[2001:DB8::1]:8000', '[::ffff:127.0.0.1]:8000',
])
def test_local_names_and_addresses_are_served(host):
    assert _send([('host', host)], method='GET', path='/api/health')[0] == 200
    assert _connect(host)[0] == 'websocket.accept'


@pytest.mark.parametrize('host', [
    'evil.example', 'evil.example:8000', 'localhost.evil.example', 'evillocalhost', '.localhost', 'a..localhost',
    'localhost..', '127.0.0.1.evil.example', '2130706433', '0x7f.0.0.1', '127.1', '', ' ', ':8000',
    'localhost:', 'localhost:x', 'localhost:8000:1', 'user@localhost', 'evil.example@127.0.0.1', '::1', '[::1',
    '[127.0.0.1]', '[localhost]', '[fe80::1%25eth0]', 'localhost, evil.example', 'localhost/evil', 'loc\xe4l',
])
def test_any_other_name_is_refused(host):
    status, _, body = _send([('host', host)], method='GET', path='/api/health')
    assert status == 403 and HOST_REFUSED in body
    assert _connect(host) == ('websocket.close', {}, HOST_REFUSED)


@pytest.mark.parametrize('headers', [[], [('host', LOCAL), ('host', 'evil.example')], [('host', LOCAL)] * 2])
def test_a_missing_or_repeated_host_is_refused(headers):
    assert _send(headers, method='GET', path='/api/health')[0] == 403


def test_the_forwarded_name_is_not_trusted():
    assert _post('evil.example', x_forwarded_host=LOCAL)[0] == 403
    assert _post(origin='http://evil.example', x_forwarded_host='evil.example')[0] == 403


def test_the_page_itself_says_what_to_do():
    status, headers, body = _send([('host', 'evil.example')], method='GET', path='/')
    assert (status, body) == (403, HOST_REFUSED)
    assert headers['content-type'].startswith('text/plain')


@pytest.mark.parametrize('path', ['/api/folders', '/api/folders/1', '/api/health'])
def test_a_host_no_url_can_hold_is_refused_not_an_error(path):
    assert _send([('host', '[::1')], method='GET', path=path)[0] == 403


def test_the_preflight_of_a_development_address_is_answered():
    def preflight(origin, host=LOCAL):
        return _send([('host', host), ('origin', origin), ('access-control-request-method', 'PUT')], method='OPTIONS')

    status, headers, _ = preflight('http://localhost:5173')
    assert (status, headers['access-control-allow-origin']) == (200, 'http://localhost:5173')
    assert 'access-control-allow-origin' not in preflight('http://evil.example')[1]
    assert preflight('http://localhost:5173', 'evil.example')[0] == 403


def test_an_allowed_answer_keeps_its_cors_headers():
    _, headers, _ = _post(origin='http://localhost:5173')
    assert headers['access-control-allow-origin'] == 'http://localhost:5173'


def test_accounts_without_a_way_to_sign_in_are_no_protection(monkeypatch):
    """Every caller is the administrator until a provider is set up."""
    monkeypatch.setenv('REFCHECKER_MULTIUSER', 'true')
    monkeypatch.setattr(auth, 'MULTIUSER_MODE', True)
    assert auth.get_available_providers() == []
    assert _post(origin='http://evil.example')[0] == 403
    assert _post('evil.example')[0] == 403
    assert _post(origin='http://127.0.0.1:8000')[0] == REACHED


def test_with_accounts_nothing_changes(monkeypatch):
    monkeypatch.setenv('REFCHECKER_MULTIUSER', 'true')
    monkeypatch.setattr(auth, 'MULTIUSER_MODE', True)
    monkeypatch.setattr(auth, 'GITHUB_CLIENT_ID', 'synthetic')
    monkeypatch.setattr(auth, 'GITHUB_CLIENT_SECRET', 'synthetic')
    get = _send([('host', 'evil.example')], method='GET', path='/api/health')
    assert get[0] == 200
    assert _post('evil.example', origin='http://other.example')[0] == 401  # answered by the sign-in
    assert _connect('evil.example', origin='http://other.example')[1:] != ({}, SITE_REFUSED)


# ---- names and addresses from the settings ----

def _configured(origins=(), hosts=''):
    from backend.request_origin import RequestOriginMiddleware

    async def app(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b''})

    return RequestOriginMiddleware(app, allowed_origins=origins, allowed_hosts=hosts)


@pytest.mark.parametrize('host, status', [
    ('nas.local:8000', 200), ('NAS.local.', 200), ('refs.example', 200), ('sub.refs.example', 403),
    ('local', 403), ('anything.example', 403), ('*', 403),
])
def test_names_from_the_setting_are_served(host, status):
    app = _configured(hosts=' nas.local , Refs.example:443,, *, *.example, https://anything.example')
    assert _send([('host', host)], method='GET', app=app)[0] == status


@pytest.mark.parametrize('site_url', ['https://refs.example', 'https://Refs.example/', 'https://refs.example:443/app'])
def test_the_site_url_is_served_and_trusted(site_url):
    app = _configured(origins=[site_url])
    assert _send([('host', 'refs.example')], app=app)[0] == 200
    # The proxy may pass its own name or that of the server on.
    for host in ('refs.example', LOCAL):
        assert _send([('host', host), ('origin', 'https://refs.example')], app=app)[0] == 200
        assert _send([('host', host), ('origin', 'https://refs.example:8443')], app=app)[0] == 403


@pytest.mark.parametrize('site_url, warned', [
    ('https://refs.example', False), ('/', False), ('refs.example', True), (' https://refs.example', True),
])
def test_an_unusable_setting_is_named_in_the_log(caplog, site_url, warned):
    _configured(origins=[site_url], hosts='nas.local')
    assert ('SITE_URL' in caplog.text) == warned and 'REFCHECKER_ALLOWED_HOSTS' not in caplog.text
    _configured(hosts='nas.local,https://nas.local')
    assert "REFCHECKER_ALLOWED_HOSTS: 'https://nas.local'" in caplog.text


def test_the_scheme_of_the_site_url_counts():
    app = _configured(origins=['https://refs.example'])
    assert _send([('host', LOCAL), ('origin', 'http://refs.example')], app=app)[0] == 403


def test_the_web_ui_can_show_why_the_api_refused():
    _, headers, body = _post(origin='http://evil.example')
    assert headers['content-type'] == 'application/json' and json.loads(body) == {'detail': SITE_REFUSED}


def test_one_ipv6_address_may_be_written_in_two_ways():
    assert _post('[::1]:8000', origin='http://[0:0:0:0:0:0:0:1]:8000')[0] == REACHED


@pytest.mark.parametrize('site_url', ['', '/', 'refs.example', 'null'])
def test_an_unusable_site_url_allows_nothing(site_url):
    app = _configured(origins=[site_url])
    assert _send([('host', 'refs.example')], app=app)[0] == 403
    assert _send([('host', LOCAL), ('origin', 'null')], app=app)[0] == 403
