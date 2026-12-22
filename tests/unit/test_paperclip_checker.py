from __future__ import annotations

import sys
import types

import pytest

from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.paperclip import PaperclipReferenceChecker


def test_paperclip_init_supports_auth_strategy_constructor(monkeypatch):
    class FakeAPIKeyAuth:
        def __init__(self, api_key: str):
            self.api_key = api_key

    class FakePaperclipClient:
        def __init__(self, auth):
            self.auth = auth

    fake_module = types.SimpleNamespace(
        APIKeyAuth=FakeAPIKeyAuth,
        PaperclipClient=FakePaperclipClient,
    )
    monkeypatch.setitem(sys.modules, "gxl_paperclip", fake_module)

    checker = PaperclipReferenceChecker(api_key="pc-auth-key")

    assert checker.enabled is True
    assert checker.client is not None
    assert isinstance(checker.client.auth, FakeAPIKeyAuth)
    assert checker.client.auth.api_key == "pc-auth-key"


def test_paperclip_init_supports_legacy_api_key_constructor(monkeypatch):
    seen: dict[str, str] = {}

    class FakePaperclipClient:
        def __init__(self, api_key: str):
            seen["api_key"] = api_key

    fake_module = types.SimpleNamespace(PaperclipClient=FakePaperclipClient)
    monkeypatch.setitem(sys.modules, "gxl_paperclip", fake_module)

    checker = PaperclipReferenceChecker(api_key="pc-legacy-key")

    assert checker.enabled is True
    assert seen["api_key"] == "pc-legacy-key"


def test_safe_call_reads_execute_result_papers(monkeypatch):
    class FakeAPIKeyAuth:
        def __init__(self, api_key: str):
            self.api_key = api_key

    class FakeExecuteResult:
        @property
        def papers(self):
            return [{"doi": "10.1000/example"}]

    class FakePaperclipClient:
        def __init__(self, auth):
            self.auth = auth

        def lookup(self, *_args, **_kwargs):
            return FakeExecuteResult()

    fake_module = types.SimpleNamespace(
        APIKeyAuth=FakeAPIKeyAuth,
        PaperclipClient=FakePaperclipClient,
    )
    monkeypatch.setitem(sys.modules, "gxl_paperclip", fake_module)

    checker = PaperclipReferenceChecker(api_key="pc-auth-key")
    results = checker.lookup_by_doi("10.1000/example")

    assert results == [{"doi": "10.1000/example"}]


def _enabled_checker(lookup):
    checker = PaperclipReferenceChecker.__new__(PaperclipReferenceChecker)
    checker.enabled = True
    checker.client = types.SimpleNamespace(lookup=lookup)
    return checker


def test_sdk_failure_is_reported_as_api_failure_not_as_no_match():
    class RequestTimeoutError(Exception):
        pass

    def lookup(*args, **kwargs):
        raise RequestTimeoutError('secret-bearing detail')

    data, findings, url = _enabled_checker(lookup).verify_reference({'title': 'Some Paper', 'doi': '10.1/x'})

    assert data is None and url is None
    assert [finding['error_type'] for finding in findings] == ['api_failure']
    assert findings[0]['http_status'] is None
    assert 'secret' not in findings[0]['error_details']


def test_sdk_rate_limit_is_reported_with_status_429():
    class RateLimitError(Exception):
        pass

    def lookup(*args, **kwargs):
        raise RateLimitError()

    _, findings, _ = _enabled_checker(lookup).verify_reference({'title': 'Some Paper'})

    assert findings[0]['error_type'] == 'api_failure'
    assert findings[0]['http_status'] == 429


def test_doi_throttling_remains_visible_if_title_also_fails():
    class RateLimitError(Exception):
        pass

    calls = []

    def lookup(kind, key, **kwargs):
        calls.append(kind)
        if kind == 'doi':
            raise RateLimitError()
        raise TimeoutError()

    data, findings, _ = _enabled_checker(lookup).verify_reference({'title': 'Some Paper', 'doi': '10.1000/example'})

    assert calls == ['doi', 'title']
    assert data is None
    assert findings[0]['http_status'] == 429


def test_answered_lookup_without_candidates_stays_no_match():
    assert _enabled_checker(lambda *args, **kwargs: []).verify_reference({'title': 'Some Paper'}) == (None, [], None)


@pytest.mark.parametrize('title_results, expected', [
    ([{'title': 'A shared catalogue record', 'url': 'https://example.invalid/paper'}], 'match'),
    ([{'title': 'An unrelated conference submission'}], 'failure'),
    ([], 'failure'),
])
def test_doi_outage_keeps_title_fallback_available(title_results, expected):
    calls = []

    def lookup(kind, key, **kwargs):
        calls.append(kind)
        if kind == 'doi':
            raise TimeoutError('secret-bearing detail')
        return title_results

    data, findings, url = _enabled_checker(lookup).verify_reference({
        'doi': '10.1000/example', 'title': 'A shared catalogue record',
    })

    assert calls == ['doi', 'title']
    if expected == 'match':
        assert (data, findings, url) == (title_results[0], [], title_results[0]['url'])
    else:
        assert data is None and url is None
        assert findings[0]['error_type'] == 'api_failure'
        assert 'secret' not in findings[0]['error_details']


@pytest.mark.parametrize('doi_results, title_results, reason, negatives', [
    (None, [{'title': 'A shared catalogue record'}], None, None),
    (None, [], 'provider_failure', 0),
    ([], [], 'no_match', 1),
    ([], None, 'provider_failure', 0),
    (None, None, 'provider_failure', 0),
])
def test_hybrid_distinguishes_paperclip_fallback_from_an_unanswered_lookup(
    monkeypatch, doi_results, title_results, reason, negatives,
):
    calls = []

    def lookup(kind, key, **kwargs):
        calls.append(kind)
        results = doi_results if kind == 'doi' else title_results
        if results is None:
            raise TimeoutError()
        return results

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    hybrid = EnhancedHybridReferenceChecker(enable_openalex=False, enable_arxiv_citation=False)
    hybrid.paperclip = _enabled_checker(lookup)
    monkeypatch.setattr(hybrid, '_cross_verify_secondary', lambda *_args: None)
    waits = []
    monkeypatch.setattr(hybrid, '_wait_or_cancel', waits.append)
    reference = {'doi': '10.1000/example', 'title': 'A shared catalogue record'}

    data, findings, _ = hybrid.verify_reference(reference)

    if reason is None:
        assert data['title'] == reference['title']
        assert calls == ['doi', 'title']
        assert not any(finding.get('error_type') == 'api_failure' for finding in findings)
    else:
        assert data is None
        assert findings[0]['verification_reason'] == reason
        assert findings[0]['sources_negative'] == negatives
        assert calls == (['doi', 'title'] * (2 if reason == 'provider_failure' else 1))
    assert len([seconds for seconds in waits if seconds > 0]) == (1 if reason == 'provider_failure' else 0)
