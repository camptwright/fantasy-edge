import json
from datetime import datetime, timezone
import pytest
from httpx import ASGITransport, AsyncClient
from src.services.research_evidence_status import read


def test_status_omits_player_rows_and_retains_versioned_summary(tmp_path):
    directory=tmp_path/'served-decision-forecasts'/'reports'
    directory.mkdir(parents=True)
    (directory/'report.json').write_text(json.dumps({'status':'actual_served_prospective_research',
        'generated_at':'2026-10-28T12:00:00+00:00','paired_rows':[{'player_id':'private-player'}],
        'cohorts':[{'provider':'sleeper','engine_version':'old','capture_kind':'actual_served_decision_v1',
                    'all_paired':{'n':10,'weeks':[8]},'by_position':{},'by_week':[]}]}))
    status=read(root=tmp_path,now=datetime(2026,10,28,13,tzinfo=timezone.utc))
    assert 'private-player' not in json.dumps(status)
    assert status['served_cohorts'][0]['current_model_version'] is False
    assert status['serving_override']['status']=='owner_override'


@pytest.mark.asyncio
@pytest.mark.parametrize('module',['src.api.main','src.api.workspace_app'])
async def test_research_evidence_is_authenticated_and_read_only(monkeypatch,module):
    import importlib
    from src.api.auth import require_fantasy_token
    from src.api.routers import research_evidence
    app=importlib.import_module(module).app
    monkeypatch.setattr(research_evidence,'read',lambda:{'status':'no_report_yet'})
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.get('/api/v2/fantasy/research-evidence')).status_code==401
        prior=app.dependency_overrides.get(require_fantasy_token)
        app.dependency_overrides[require_fantasy_token]=lambda:None
        try:
            response=await client.get('/api/v2/fantasy/research-evidence')
            assert response.status_code==200
            assert response.headers['cache-control']=='no-store'
            assert (await client.post('/api/v2/fantasy/research-evidence')).status_code==405
        finally:
            if prior is None:app.dependency_overrides.pop(require_fantasy_token,None)
            else:app.dependency_overrides[require_fantasy_token]=prior
