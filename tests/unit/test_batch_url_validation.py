"""Bulk URL / arXiv-ID submissions are validated before any check is created."""
import asyncio
import importlib
import threading

import pytest
from fastapi import HTTPException


@pytest.fixture
def api_main(monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_batch_url_validation")
    module = importlib.reload(importlib.import_module("backend.main"))
    created = []

    async def resolve_llm(**_kwargs):
        return ("anthropic", None, None, None, None, None, None, None)

    async def no_key(value):
        return value

    async def allow(_user_id):
        return True

    async def noop(*_args, **_kwargs):
        return None

    async def create_pending_check(**kwargs):
        created.append(kwargs["paper_source"])
        return len(created)

    monkeypatch.setattr(module, "_resolve_llm_config_for_request", resolve_llm)
    monkeypatch.setattr(module, "_resolve_semantic_scholar_api_key", no_key)
    monkeypatch.setattr(module, "_resolve_paperclip_api_key", no_key)
    monkeypatch.setattr(module, "_acquire_user_check_slot", allow)
    monkeypatch.setattr(module, "_release_user_check_slot", noop)
    monkeypatch.setattr(module, "_log_usage_event_safe", noop)
    monkeypatch.setattr(module, "run_check", noop)
    monkeypatch.setattr(module.db, "create_pending_check", create_pending_check)
    module._test_created = created
    return module


def _start(api_main, urls):
    user = api_main.UserInfo(id=1, email="user@example.com", name="User", provider="github", is_admin=False)

    async def run():
        result = await api_main.start_batch_check(api_main.BatchUrlsRequest(urls=urls), current_user=user)
        # Let the scheduled no-op tasks finish inside this loop.
        await asyncio.sleep(0)
        return result

    return asyncio.run(run())


def test_batch_rejects_entries_that_are_neither_url_nor_arxiv_id(api_main):
    with pytest.raises(HTTPException) as exc:
        _start(api_main, ["2401.12345", "not a url", "http://"])

    assert exc.value.status_code == 422
    invalid = exc.value.detail["invalid"]
    assert [(item["index"], item["value"]) for item in invalid] == [(1, "not a url"), (2, "http://")]
    assert all(item["reason"] for item in invalid)
    assert api_main._test_created == []


def test_batch_reports_an_unparseable_url_as_invalid_instead_of_failing(api_main):
    with pytest.raises(HTTPException) as exc:
        _start(api_main, ["2401.12345", "http://[abc"])

    assert exc.value.status_code == 422
    invalid = exc.value.detail["invalid"]
    assert [(item["index"], item["reason"]) for item in invalid] == [(1, "The URL has no valid host name")]
    assert api_main._test_created == []


def test_batch_accepts_urls_and_arxiv_identifiers(api_main, monkeypatch):
    from refchecker.utils import url_utils
    _public_dns(monkeypatch, url_utils)
    urls = [
        "2401.12345",
        "2309.12345v2",
        "arXiv:2303.18223",
        "hep-th/9901001",
        "https://arxiv.org/abs/2312.00001",
        "https://public.example/paper.pdf",
    ]

    result = _start(api_main, urls)

    assert result["total_papers"] == len(urls)
    assert api_main._test_created == urls



def _public_dns(monkeypatch, url_utils):
    import socket

    def fake_getaddrinfo(host, port, type=0):
        if host in {"public.example", "arxiv.org"}:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]
        raise AssertionError(f"unexpected DNS lookup for {host}")

    monkeypatch.setattr(url_utils.socket, "getaddrinfo", fake_getaddrinfo)


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",
    "http://127.0.0.1:8000/admin",
    "http://localhost/paper.pdf",
])
def test_batch_rejects_internal_addresses_before_creating_checks(api_main, url):
    with pytest.raises(HTTPException) as exc:
        _start(api_main, ["2401.12345", url])

    assert exc.value.status_code == 422
    invalid = exc.value.detail["invalid"]
    assert [(item["index"], item["value"]) for item in invalid] == [(1, url)]
    assert invalid[0]["reason"]
    assert api_main._test_created == []


def test_batch_resolves_normalized_host_once_regardless_of_scheme_or_port(api_main, monkeypatch):
    seen = []
    monkeypatch.setattr(api_main, "validate_remote_fetch_url", seen.append)
    entries = ["https://Public.Example./first", "http://public.example:8080/second"]
    assert asyncio.run(api_main._remote_source_problems(entries)) == []
    assert seen == entries[:1]


def test_batch_caps_concurrent_dns_jobs(api_main, monkeypatch):
    lock, release = threading.Lock(), threading.Event()
    active = peak = 0

    def lookup(_url):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(active, peak)
            if active > 8:
                release.set()
        release.wait(0.03)
        with lock:
            active -= 1

    monkeypatch.setattr(api_main, "validate_remote_fetch_url", lookup)
    entries = [f"https://host-{i}.example/paper" for i in range(24)]
    assert asyncio.run(api_main._remote_source_problems(entries)) == []
    assert 1 <= peak <= 8


def test_batch_fails_closed_on_dns_deadline(api_main, monkeypatch):
    monkeypatch.setattr(api_main, "_BATCH_DNS_TIMEOUT", 0.01, raising=False)
    monkeypatch.setattr(api_main, "validate_remote_fetch_url", lambda _url: threading.Event().wait(0.1))
    entries = ["https://public.example/first", "https://public.example/second"]
    assert [item["index"] for item in asyncio.run(api_main._remote_source_problems(entries))] == [0, 1]


def test_batch_reports_dns_rejection_without_resolver_details(api_main, monkeypatch, caplog):
    detail = "Synthetic resolver rejection for 192.0.2.17"

    def reject(_url):
        raise ValueError(detail)

    monkeypatch.setattr(api_main, "validate_remote_fetch_url", reject)
    with pytest.raises(HTTPException) as exc:
        _start(api_main, ["https://public.example/paper"])

    assert exc.value.status_code == 422
    assert exc.value.detail["invalid"][0]["reason"] == "The host is not publicly reachable"
    assert detail in caplog.text
