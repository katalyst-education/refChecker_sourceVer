import json

from refchecker.utils.cache_utils import (
    BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION,
    cache_llm_response,
    cached_llm_response,
    bibliography_cache_filename,
    cache_bibliography,
    cache_key_for_spec,
    cached_bibliography,
    llm_cache_identity_from_extractor,
)


class _Provider:
    model = "gpt-4.1"
    endpoint = "https://api.example.test/v1"


class _Extractor:
    llm_provider = _Provider()


def test_bibliography_cache_is_scoped_by_llm_identity(tmp_path):
    input_spec = "https://openreview.net/forum?id=testPaper123"
    bibliography = [{"title": "A cached reference"}]
    current_identity = llm_cache_identity_from_extractor(_Extractor())

    cache_bibliography(str(tmp_path), input_spec, bibliography, current_identity)

    assert cached_bibliography(str(tmp_path), input_spec, current_identity) == bibliography
    assert cached_bibliography(str(tmp_path), input_spec, current_identity.replace("gpt-4.1", "gpt-4o")) is None


def test_bibliography_cache_ignores_legacy_unscoped_file(tmp_path):
    input_spec = "https://openreview.net/forum?id=testPaper123"
    entry_dir = tmp_path / cache_key_for_spec(input_spec)
    entry_dir.mkdir()
    legacy_bibliography = [{"title": "Legacy cached reference"}]
    (entry_dir / "bibliography.json").write_text(json.dumps(legacy_bibliography), encoding="utf-8")

    assert cached_bibliography(str(tmp_path), input_spec, "OpenAIProvider:gpt-4.1:") is None


def test_bibliography_cache_filename_is_llm_specific():
    assert bibliography_cache_filename("OpenAIProvider:gpt-4.1:refparse-v4") != bibliography_cache_filename("OpenAIProvider:gpt-4o:refparse-v4")
    assert bibliography_cache_filename("OpenAIProvider:gpt-4.1:refparse-v4").startswith("bibliography_")


def test_llm_cache_identity_from_extractor_includes_provider_model_and_endpoint():
    assert llm_cache_identity_from_extractor(_Extractor()) == (
        f"_Provider:gpt-4.1:https://api.example.test/v1:{BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION}"
    )
    assert llm_cache_identity_from_extractor(None) == (
        f"no_llm:{BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION}"
    )


def test_bibliography_cache_ignores_previous_extraction_version(tmp_path):
    input_spec = 'workshop.pdf'
    stale_bibliography = [{'title': 'Axioms', 'venue': ''}]
    stale_identity = '_Provider:gpt-4.1:https://api.example.test/v1:refparse-v13:mode=cascade'

    cache_bibliography(str(tmp_path), input_spec, stale_bibliography, stale_identity)

    identity = llm_cache_identity_from_extractor(_Extractor(), 'cascade')
    assert cached_bibliography(str(tmp_path), input_spec, identity) is None


def test_bibliography_cache_ignores_intermediate_document_kind_extraction_version(tmp_path):
    # refparse-v14 rows were cached while the thesis, report and wrap handling still changed.
    input_spec = 'workshop.pdf'
    stale_bibliography = [{'title': 'Tables of zorp constants', 'type': 'report', 'institution': 'Nordstadt'}]
    stale_identity = '_Provider:gpt-4.1:https://api.example.test/v1:refparse-v14:mode=cascade'

    cache_bibliography(str(tmp_path), input_spec, stale_bibliography, stale_identity)

    identity = llm_cache_identity_from_extractor(_Extractor(), 'cascade')
    assert identity == stale_identity.replace('refparse-v14', BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION)
    assert identity != stale_identity
    assert cached_bibliography(str(tmp_path), input_spec, identity) is None


def test_lists_cached_with_gaps_are_read_again(tmp_path):
    # Until refparse-v15 a list was cached although LLM blocks of it were lost.
    input_spec = 'workshop.pdf'
    stale_identity = '_Provider:gpt-4.1:https://api.example.test/v1:refparse-v15:mode=cascade'
    cache_bibliography(str(tmp_path), input_spec, [{'title': 'The only block that was read'}], stale_identity)
    cache_llm_response(str(tmp_path), 'gpt-4.1', 'prompt of one block', response={'text': 'answer'})

    identity = llm_cache_identity_from_extractor(_Extractor(), 'cascade')
    assert cached_bibliography(str(tmp_path), input_spec, identity) is None
    # Reading again only asks the LLM for the blocks it has not answered yet.
    assert cached_llm_response(str(tmp_path), 'gpt-4.1', 'prompt of one block') == {'text': 'answer'}


def test_offline_lists_cached_with_gaps_are_read_again(tmp_path):
    # Until refparse-v17 only the LLM path reported omitted entries.
    cache_bibliography(str(tmp_path), 'thesis.pdf', [{'title': 'One of two'}], 'no_llm:refparse-v17:mode=cascade')

    identity = llm_cache_identity_from_extractor(None, 'cascade')
    assert identity.startswith('no_llm') and cached_bibliography(str(tmp_path), 'thesis.pdf', identity) is None


def test_bibliography_cache_reextracts_after_unicode_and_ditto_author_fix(tmp_path):
    input_spec = 'dissertation.pdf'
    stale_identity = '_Provider:gpt-4.1:https://api.example.test/v1:refparse-v5:mode=cascade'
    cache_bibliography(str(tmp_path), input_spec, [
        {'title': 'A solar cell article', 'authors': ['Unknown Author']},
    ], stale_identity)

    identity = llm_cache_identity_from_extractor(_Extractor(), 'cascade')
    assert cached_bibliography(str(tmp_path), input_spec, identity) is None
