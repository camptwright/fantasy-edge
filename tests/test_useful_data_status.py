import pytest
from httpx import ASGITransport,AsyncClient
from src.services.useful_data_status import prometheus


def test_metrics_never_emit_zero_for_missing_or_stale_queues():
    payload={'fantasy':{'configured_leagues':1,'leagues':[{'league_id':'L','valid':False}]},
             'forecast_capture':{},'queue_observation':{'status':'stale','waiting':{'freshness':0}}}
    result=prometheus(payload)
    assert 'fantasy_edge_snapshot_valid{league="L"} 0' in result
    assert 'fantasy_edge_queue_waiting' not in result
    assert 'capture_age_seconds' not in result
    payload['queue_observation']['status']='current'
    result=prometheus(payload)
    assert 'fantasy_edge_queue_waiting{queue="freshness"} 0' in result
    assert 'queue="evaluation"' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('module',['src.api.main','src.api.workspace_app'])
async def test_operational_metrics_are_authenticated(module):
    from importlib import import_module
    async with AsyncClient(transport=ASGITransport(app=import_module(module).app),base_url='http://test') as client:
        assert (await client.get('/metrics')).status_code==401
        assert (await client.get('/api/v2/operations/usefulness')).status_code==401
