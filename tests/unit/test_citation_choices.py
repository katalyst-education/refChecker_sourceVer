import asyncio

import pytest

from backend.database import Database
from refchecker.utils.citation_choices import choice_key, resolve_citation_warning


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def scenario(tmp_path):
    db = Database(str(tmp_path / 'choices.db'))
    run(db.init_db())
    previous = dict(title='A sufficiently long citation title', authors=['A. Smith'],
                    year=2020, venue='Journal, vol &#x20;', doi='10.1234/previous', status='verified')
    current = dict(previous, doi='10.1234/current', venue='Journal')
    run(db.upsert_verified_reference(previous))
    warning = run(db.cross_check_seen_refs(current))[0]
    warning['warning_type'] = 'cache_inconsistency'
    reference = dict(current, status='warning', errors=[], warnings=[warning])
    return db, current, previous, warning, reference


@pytest.mark.parametrize('decision', ['current', 'previous', 'both'])
def test_decisions_persist_and_apply_per_user(scenario, decision):
    db, current, previous, warning, reference = scenario
    updated, choice = resolve_citation_warning(reference, warning, decision)
    check_id = run(db.create_pending_check('Paper', 'upload', 'text', user_id=7))
    run(db.replace_check_references(check_id, [reference], user_id=7))
    run(db.update_check_status(check_id, 'completed'))
    stored = run(db.get_check_references(check_id, user_id=7))[0]
    updated, choice = resolve_citation_warning(stored, warning, decision)
    key = choice_key(warning['current_citation'], warning['previous_citation'])
    assert run(db.replace_check_reference_if_unchanged(
        check_id, stored, updated, user_id=7, citation_choice=(7, key, choice))) == 'saved'
    loaded = run(db.get_check_references(check_id, user_id=7))[0]
    assert loaded['warnings'] == []
    assert loaded['citation_choices'][0]['decision'] == decision
    assert loaded['status'] == 'verified'
    assert bool(run(db.cross_check_seen_refs(current, user_id=7))) == (decision == 'previous')
    assert run(db.cross_check_seen_refs(current, user_id=8))
    assert run(db.cross_check_seen_refs(dict(current, year=2024), user_id=7))
    if decision == 'previous':
        assert loaded['preferred_citation']['doi'] == previous['doi']
    # Stale requests leave the already-saved choice untouched.
    assert run(db.replace_check_reference_if_unchanged(
        check_id, stored, reference, user_id=7, citation_choice=(7, key, {}))) == 'reference_changed'
    assert run(db.get_user_preference(7, key))


def test_legacy_warning_hydration_decodes_entities_and_preserves_findings(scenario):
    db, current, previous, warning, reference = scenario
    legacy = {k: warning[k] for k in ('warning_type', 'cached_identity', 'cached_title', 'diffs')}
    hydrated = run(db.citation_comparison(current, legacy))
    assert hydrated['previous_citation']['venue'] == 'Journal, vol'
    reference['warnings'] = [legacy, {'warning_type': 'year', 'warning_details': 'Check year'}]
    reference['errors'] = [{'error_type': 'author', 'error_details': 'Check author'}]
    updated, _ = resolve_citation_warning(reference, hydrated, 'both')
    assert updated['status'] == 'error'
    assert updated['warnings'] == reference['warnings'][1:]
    assert updated['errors'] == reference['errors']


def test_history_endpoint_resolves_existing_warning(scenario, monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.auth import require_user, UserInfo
    db, current, _, warning, reference = scenario
    check_id = run(db.create_pending_check('Paper', 'upload', 'text', user_id=7))
    legacy = {k: warning[k] for k in ('warning_type', 'cached_identity', 'cached_title', 'diffs')}
    reference['warnings'] = [legacy]
    run(db.replace_check_references(check_id, [reference], user_id=7))
    run(db.update_check_status(check_id, 'completed'))
    monkeypatch.setattr(main, 'db', db)
    main.app.dependency_overrides[require_user] = lambda: UserInfo(id=7, provider='test')
    try:
        client = TestClient(main.app)
        route = f'/api/history/{check_id}/references/pos:0'
        comparison = client.get(route + '/citation-comparison')
        assert comparison.status_code == 200
        assert comparison.json()[0]['previous_citation']['venue'] == 'Journal, vol'
        response = client.post(route + '/warning-decision', json={
            'warning_type': 'cache_inconsistency', 'decision': 'both',
            'cached_identity': warning['cached_identity'],
        })
        assert response.status_code == 200, response.text
        assert response.json()['reference']['warnings'] == []
        assert run(db.cross_check_seen_refs(current, user_id=7)) == []
    finally:
        main.app.dependency_overrides.clear()


@pytest.mark.parametrize('decision', ['current', 'both'])
def test_cache_replay_uses_saved_choices_and_clears_cached_account_data(scenario, monkeypatch, decision):
    import json
    from backend import database, refchecker_wrapper
    db, current, _, warning, reference = scenario
    _, choice = resolve_citation_warning(reference, warning, decision)
    run(db.set_user_preference(0, choice_key(warning['current_citation'], warning['previous_citation']), json.dumps(choice)))
    monkeypatch.setattr(database, 'db', db)
    monkeypatch.setattr(refchecker_wrapper, 'is_multiuser_mode', lambda: False)
    checker = refchecker_wrapper.ProgressRefChecker.__new__(refchecker_wrapper.ProgressRefChecker)
    checker.check_id = None
    replay = dict(reference, citation_choices=[{'decision': 'another account'}], preferred_citation={'title': 'Other account'})
    result = run(checker._add_citation_comparisons(current, replay))
    assert result['warnings'] == []
    assert result['status'] == 'verified'
    assert 'citation_choices' not in result
    assert 'preferred_citation' not in result


def test_accepting_both_is_symmetric(scenario):
    import json
    db, current, previous, warning, reference = scenario
    _, choice = resolve_citation_warning(reference, warning, 'both')
    run(db.set_user_preference(7, choice_key(current, warning['previous_citation']), json.dumps(choice)))
    run(db.upsert_verified_reference(current))
    assert run(db.cross_check_seen_refs(previous, user_id=7)) == []
    assert run(db.cross_check_seen_refs(previous, user_id=8))
