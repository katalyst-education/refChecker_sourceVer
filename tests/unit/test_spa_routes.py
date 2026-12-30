from fastapi.testclient import TestClient


def test_spa_fallback_serves_deep_links_but_not_unknown_api_routes():
    from backend.main import app

    client = TestClient(app)
    shell = client.get('/')
    assert shell.status_code == 200
    assert shell.headers['content-type'].startswith('text/html')
    for path in ('/folders', '/library', '/stats', '/settings', '/help',
                 '/batch/synthetic-batch', '/check/9999', '/does-not-exist'):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers['content-type'].startswith('text/html'), path
        assert response.headers['cache-control'] == 'no-cache', path
        assert response.content == shell.content, path

    missing_api = client.get('/api/does-not-exist')
    assert missing_api.status_code == 404
    assert missing_api.json() == {'detail': 'API endpoint not found'}
