from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Response

from src.services import workspace_background as bg
from src.services.forecast_evidence import digest
from src.models.governance import DerivedCheckpoint


def evidence():
    now=datetime.now(timezone.utc)
    data={'recipe_version':'model-a','read_model':{'generated_at':(now-timedelta(seconds=20)).isoformat(),
        'expires_at':(now+timedelta(minutes=2)).isoformat(),'input_revision':123}}
    payload={'recipe':'summary-v1','source_generated_at':data['read_model']['generated_at'],
        'source_revision':123,'source_model_version':'model-a','generated_at':now.isoformat(),
        'expires_at':data['read_model']['expires_at'],'data':{'status':'research','rows':[]}}
    return data,payload


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['source_time','revision','model','recipe','expired','future','source_future','digest','expires','malformed'])
async def test_cached_summary_withholds_source_version_or_time_mismatch(monkeypatch,change):
    monkeypatch.setattr(bg,'recipe',lambda:'summary-v1')
    data,payload=evidence()
    if change=='source_time':data['read_model']['generated_at']='2000-01-01T00:00:00+00:00'
    elif change=='revision':data['read_model']['input_revision']=124
    elif change=='model':data['recipe_version']='model-b'
    elif change=='recipe':payload['recipe']='old-code'
    elif change=='expired':
        payload['expires_at']=data['read_model']['expires_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
    elif change=='future':payload['generated_at']=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
    elif change=='source_future':
        payload['source_generated_at']=data['read_model']['generated_at']=(datetime.now(timezone.utc)+timedelta(seconds=20)).isoformat()
    elif change=='expires':data['read_model']['expires_at']='2000-01-01T00:00:00+00:00'
    elif change=='malformed':payload['data']=42
    db=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(payload=payload,digest='bad' if change=='digest' else digest(payload))))
    assert await bg.cached(db,'L','standings',data) is None


@pytest.mark.asyncio
async def test_cached_summary_requires_intact_source_and_payload(monkeypatch):
    monkeypatch.setattr(bg,'recipe',lambda:'summary-v1')
    data,payload=evidence()
    db=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(payload=payload,digest=digest(payload))))
    assert await bg.cached(db,'L','standings',data)==payload['data']
    assert await bg.cached(db,'L','standings',None) is None
    assert await bg.cached(db,'L','standings',{}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint,kind', [('league_standings','standings'),('trade_ideas','trade-ideas')])
async def test_get_routes_read_saved_summary_without_heavy_solver(monkeypatch,endpoint,kind):
    from src.api.routers import workspace
    monkeypatch.setattr(bg,'recipe',lambda:'summary-v1')
    data,payload=evidence()
    async def read(_db,_league):return deepcopy(data)
    def forbidden(*_args,**_kwargs):raise AssertionError('A GET attempted background computation')
    monkeypatch.setattr(workspace,'read',read)
    monkeypatch.setattr(workspace,'compute_standings',forbidden)
    monkeypatch.setattr(workspace,'compute_trade_ideas',forbidden)
    async def get(model,key):
        return SimpleNamespace(payload=payload,digest=digest(payload)) if model is DerivedCheckpoint else SimpleNamespace()
    db=SimpleNamespace(get=AsyncMock(side_effect=get))
    assert (await getattr(workspace,endpoint)('L',Response(),db)).status=='research'
    data['recipe_version']='new-model'
    assert (await getattr(workspace,endpoint)('L',Response(),db)).status=='updating'


def next_week_data():
    def player(pid,points,owners):
        return {'player_id':pid,'name':pid,'position':'RB','roster_ids':owners,
            'engine':{'status':'research','ros_points':sum(points.values()),
                'weeks':[{'week':w,'points':v,'environment':'test'} for w,v in points.items()]}}
    return {'week':8,'players':[player('mine',{9:10,10:10,11:10,12:10},[1]),
                                player('free',{9:15,10:15,11:15,12:15},[])],
            'rosters':[{'roster_id':1,'is_mine':True,'player_ids':['mine']}],
            'roster_positions':['RB'],'never_drop':[],'drop_protection':{}}


async def test_next_week_uses_future_evidence_without_missing_current_week():
    data=next_week_data()
    db=SimpleNamespace(get=AsyncMock(return_value=None))
    plans=await bg.compute_next_waivers('L',db,data)
    assert plans['status']=='available'
    assert plans['plans']['2']['weeks']==[9,10]
    assert plans['plans']['2']['rows'][0]['lineup_gain']==10
    assert plans['plans']['4']['rows'][0]['lineup_gain']==20
    assert all(w['week']!=8 for p in plans['plans'].values() for r in p['rows'] for w in r['weekly'])


async def test_next_week_does_not_zero_missing_future_projection_or_drop_protected():
    data=next_week_data();data['players'][0]['engine']['weeks']=[{'week':10,'points':10}]
    db=SimpleNamespace(get=AsyncMock(return_value=None))
    plans=await bg.compute_next_waivers('L',db,data)
    assert plans['plans']['2']['status']=='incomplete_coverage'
    assert plans['plans']['2']['rows']==[]
    data=next_week_data();data['never_drop']=['mine']
    plans=await bg.compute_next_waivers('L',db,data)
    assert plans['plans']['2']['rows']==[]
    data=next_week_data();data['_protected']={'mine':'IR'}
    plans=await bg.compute_next_waivers('L',db,data)
    assert plans['plans']['2']['rows']==[]


async def test_next_week_does_not_extend_past_regular_season():
    data=next_week_data();data['week']=18
    assert (await bg.compute_next_waivers('L',SimpleNamespace(get=AsyncMock(return_value=None)),data))['status']=='no_next_regular_season_week'


async def test_next_week_get_reads_bound_background_plan_and_never_solves(db,monkeypatch):
    from src.api.routers import workspace
    from src.models.sleeper import SleeperLeague,FantasyNeverDrop
    from src.services import availability_rates,schedule_strength,sleeper_trending,waiver_guidance
    data=next_week_data()
    data.update(status='candidate',league_id='L',read_model={'generated_at':'2026-11-02T00:00:00+00:00','expires_at':'2026-11-03T00:00:00+00:00'},
        waiver_settings={},generated_at='2026-11-02T00:00:00+00:00')
    db.add(SleeperLeague(league_id='L',platform='sleeper',sport='nfl',name='Test',season='2026',
        status='in_season',roster_positions=['RB'],settings={},scoring_settings={},raw={}))
    db.add(FantasyNeverDrop(league_id='L',player_id='mine'))
    await db.commit()
    monkeypatch.setattr(workspace,'read',AsyncMock(return_value=data))
    for name in ('attach_protected','attach_espn','attach_faab'):
        monkeypatch.setattr(workspace,name,AsyncMock())
    monkeypatch.setattr(availability_rates,'attach',AsyncMock())
    monkeypatch.setattr(schedule_strength,'latest',AsyncMock(return_value=None))
    monkeypatch.setattr(sleeper_trending,'latest',AsyncMock(return_value=None))
    saved={'status':'available','plans':{'2':{'status':'research','weeks':[9,10],'horizon_weeks':2,'rows':[
        {'add_id':'free','drop_id':'mine','lineup_gain':10,'week':9,'week_gain':5,'weeks':2,'weeks_improved':2}]}}}
    monkeypatch.setattr(bg,'cached',AsyncMock(return_value=saved))
    def forbidden(*args,**kw):raise AssertionError('GET must not invoke waiver solver')
    monkeypatch.setattr(waiver_guidance,'guidance',forbidden)
    result=await workspace.league_view('L',Response(),tool='waivers',start='next',db=db)
    assert result['engine_waivers']['start_week']==9
    assert result['engine_waivers']['start_mode']=='next'
    # A newly protected drop is suppressed even if its cached plan predates the change.
    assert result['engine_waivers'].get('rows',[])==[]
    bg.cached.assert_awaited_once()


async def test_next_week_specialist_stream_never_reuses_unbound_current_projection():
    data=next_week_data()
    data['players'] += [dict(player_id='kicker',name='kicker',position='K',weekly_points=1,roster_ids=[1]),
                       dict(player_id='free-kicker',name='free-kicker',position='K',weekly_points=20,roster_ids=[])]
    data['rosters'][0]['player_ids'].append('kicker');data['roster_positions'].append('K')
    plans=await bg.compute_next_waivers('L',SimpleNamespace(get=AsyncMock(return_value=None)),data)
    assert not any(r.get('stream') for r in plans['plans']['2']['rows'])
    for p in data['players'][-2:]:p['weekly_evidence']={'status':'pregame_provider_projection','week':9}
    plans=await bg.compute_next_waivers('L',SimpleNamespace(get=AsyncMock(return_value=None)),data)
    assert any(r.get('stream') for r in plans['plans']['2']['rows'])
