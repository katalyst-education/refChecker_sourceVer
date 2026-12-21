import socket
from types import SimpleNamespace

import pytest
import requests

from refchecker.authenticated_browser import current_authenticated_browser_profile
from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.utils import url_utils


@pytest.fixture
def fake_transport(monkeypatch):
    # These synthetic hops exercise direct pinned fetching, not the runner's proxy policy.
    monkeypatch.setenv('no_proxy', '*')
    calls = []
    responses = []

    class FakeSession:
        def __init__(self):
            self.adapters = {}
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def mount(self, prefix, adapter):
            self.adapters[prefix] = adapter

        def get(self, url, *, timeout, allow_redirects, headers=None):
            adapter = self.adapters.get("https://")
            calls.append((url, adapter.address if adapter else None, allow_redirects, headers))
            assert responses, "transport called without a stubbed response"
            return responses.pop(0)

    monkeypatch.setattr(requests, "Session", FakeSession)
    assert current_authenticated_browser_profile() is None
    return calls, responses


def test_regular_webpage_fetch_uses_pinned_hops_and_preserves_response(monkeypatch, fake_transport):
    calls, responses = fake_transport
    entry = "https://first.example/page"
    final = "https://second.example/document"
    addresses = {entry: "192.0.2.1", final: "192.0.2.2"}
    resolved = []

    def resolve(url):
        resolved.append(url)
        return [addresses[url]]

    monkeypatch.setattr(url_utils, "_resolve_remote_fetch_addresses", resolve)
    response = SimpleNamespace(status_code=200, url=final, content=b"page", headers={})
    responses.extend([SimpleNamespace(status_code=302, headers={"location": final}), response])

    assert WebPageChecker(request_delay=0)._request_page(entry) == (response, None)
    assert resolved == [entry, final]
    assert [call[:3] for call in calls] == [(url, address, False) for url, address in addresses.items()]
    assert all(call[3]["Accept"].startswith("text/html") for call in calls)


@pytest.mark.parametrize("method", ["verify_reference", "verify_raw_url_for_unverified_reference",
                                    "check_unverified_url_reference"])
@pytest.mark.parametrize("failure", ["invalid_url", "dns_error"])
def test_webpage_entry_points_report_policy_failures(monkeypatch, fake_transport, method, failure):
    calls, _ = fake_transport
    url = "https://stub.example/document"

    def resolve(_url):
        if failure == "dns_error":
            try:
                raise socket.gaierror("fake resolver failure")
            except socket.gaierror as exc:
                raise ValueError("could not resolve fake hostname") from exc
        raise ValueError("fake policy refusal")

    monkeypatch.setattr(url_utils, "_resolve_remote_fetch_addresses", resolve)
    checker = WebPageChecker(request_delay=0)
    result = getattr(checker, method)({"url": url, "title": "Example Document"})

    assert not calls
    if method == "check_unverified_url_reference":
        message = "(DNS)" if failure == "dns_error" else "unsupported address format"
        assert message in result
    else:
        assert result[0] is None and result[2] == url
        assert result[1][0]["verification_reason"] == "url_access_failed"
        assert result[1][0]["access_failure_type"] == failure
