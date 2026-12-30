"""An API key that a provider repeats in its error reaches neither the log nor the answer."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend import main
from backend.article_chat import ArticleAssistant
from backend.auth import UserInfo

pytestmark = pytest.mark.anyio

KEY = "sk-synthetic-0123456789"
REJECTED = f"The gateway rejected the request with the key {KEY} (code 7)"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _fail(*_args, **_kwargs):
    raise RuntimeError(REJECTED)


def _clean(error, caplog):
    assert error.value.detail.endswith("The gateway rejected the request with the key [API key] (code 7)")
    assert "code 7" in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("endpoint", ["summarize", "chat"])
async def test_chat_and_summary(monkeypatch, caplog, endpoint):
    monkeypatch.setattr(main, "_get_owned_check_or_404", AsyncMock(return_value={"id": 1}))
    monkeypatch.setattr(main, "_resolve_chat_grounding", AsyncMock(return_value=("Synthetic text", "pdf")))
    assistant = ArticleAssistant(provider="openai", api_key=KEY, endpoint="https://llm.example/v1", model="synthetic")
    monkeypatch.setattr(assistant, endpoint, _fail)
    monkeypatch.setattr(main, "_resolve_article_assistant", AsyncMock(return_value=assistant))
    user = UserInfo(id=0, provider="local", name="Local")
    with pytest.raises(HTTPException) as error:
        if endpoint == "chat":
            await main.chat_article(1, main._ArticleChatRequest(messages=[{"role": "user", "content": "Why?"}]), user)
        else:
            await main.summarize_article(1, main._ArticleSummaryRequest(), user)
    assert error.value.status_code == 500
    _clean(error, caplog)


async def test_connection_test(monkeypatch, caplog):
    class Provider:
        _call_llm = staticmethod(_fail)

    monkeypatch.setattr("refchecker.llm.base.create_llm_provider", lambda *_args: Provider())
    with pytest.raises(HTTPException) as error:
        await main._validate_llm_connection_or_raise(provider="openai", model="synthetic", api_key=KEY)
    assert error.value.status_code == 400
    _clean(error, caplog)


async def test_connection_test_is_not_misled_by_the_placeholder(monkeypatch):
    class Provider:
        @staticmethod
        def _call_llm(*_args):
            raise RuntimeError(f"Request invalid: {KEY} has no access to this region")

    monkeypatch.setattr("refchecker.llm.base.create_llm_provider", lambda *_args: Provider())
    with pytest.raises(HTTPException) as error:
        await main._validate_llm_connection_or_raise(provider="openai", model="synthetic", api_key=KEY)
    assert error.value.detail == "Validation failed: Request invalid: [API key] has no access to this region"


@pytest.mark.parametrize("sent, stored", [(KEY, None), (None, KEY)])
async def test_validation_of_a_profile(monkeypatch, caplog, sent, stored):
    class Provider:
        _call_llm = staticmethod(_fail)

    monkeypatch.setattr("refchecker.llm.base.create_llm_provider", lambda *_args: Provider())
    monkeypatch.setattr("refchecker.config.settings.resolve_api_key", lambda *_args: stored)
    config = main.LLMConfigValidate(provider="openai", model="synthetic", api_key=sent)
    with pytest.raises(HTTPException) as error:
        await main.validate_llm_config(config, UserInfo(id=0, provider="local", name="Local"))
    _clean(error, caplog)


async def test_a_failed_check(monkeypatch, caplog):
    from backend.refchecker_wrapper import ProgressRefChecker

    sent = []

    async def collect(kind, data):
        sent.append((kind, data))

    async def fail(self, *_args, **_kwargs):
        try:
            raise ValueError(REJECTED)
        except ValueError as cause:
            raise RuntimeError(REJECTED) from cause

    caplog.set_level("INFO")
    monkeypatch.setattr(ProgressRefChecker, "_extract_references", fail)
    checker = ProgressRefChecker(use_llm=False, progress_callback=collect)
    checker.api_key = KEY
    with pytest.raises(RuntimeError):
        await checker.check_paper("Synthetic text [1].\n\nReferences\n[1] A. Asai. 2025. First.", "text")
    assert [data["message"] for kind, data in sent if kind == "error"] == [REJECTED.replace(KEY, "[API key]")]
    assert "code 7" in caplog.text and KEY not in caplog.text
    assert "ValueError" in caplog.text and "Traceback" in caplog.text  # The traceback stays useful.
