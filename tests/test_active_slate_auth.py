import httpx
from scripts import validate_active_slate as module


async def test_api_auth_is_scoped_and_protected_pages_never_pass(monkeypatch):
    calls = []
    def respond(request):
        calls.append(request)
        if request.url.host == 'api.test':
            assert request.headers.get('Authorization') == 'Bearer SECRET'
            return httpx.Response(200, json=[])
        assert 'Authorization' not in request.headers
        return httpx.Response(401, text='Authentication required')
    original = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, 'AsyncClient', lambda **kw: original(
        transport=httpx.MockTransport(respond), **kw))
    report = await module.validate('http://api.test', 'http://dashboard.test', rounds=1, api_token='SECRET')
    assert report['status'] == 'partial_browser_verification_required'
    assert report['routes']['/signals?sport=nfl']['status'] == 'awaiting_live_quotes'
    assert report['routes']['/best-bets']['status'] == 'browser_verification_required'
    assert report['routes']['/best-bets']['http_status_codes'] == [401]
    assert len(calls) == 9 and 'SECRET' not in str(report)


async def test_unauthorized_api_is_a_failure_not_empty_coverage(monkeypatch):
    original = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, 'AsyncClient', lambda **kw: original(
        transport=httpx.MockTransport(lambda request: httpx.Response(401)), **kw))
    report = await module.validate('http://api.test', 'http://dashboard.test', rounds=1)
    assert report['status'] == 'failed'
    assert report['routes']['/signals?sport=nfl']['http_status_codes'] == [401]
