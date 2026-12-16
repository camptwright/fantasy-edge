from src.api.routers.workspace import Overview, PlayerDetail, EngineWeek
from src.services.workspace_view_response import trim
import pytest
from fastapi import Response, HTTPException


def sample():
    return Overview(league_id='L', status='snapshot_available', message='Current checkpoint',
        roster_players=[PlayerDetail(player_id='mine',name='Mine',engine_weeks=[EngineWeek(week=6,points=12,environment='research')])],
        comparison_players=[PlayerDetail(player_id='mine',name='Mine',history_status='complete'),
                            PlayerDetail(player_id='other',name='Other',history_status='complete')])


def test_tool_views_do_not_send_unrelated_large_sections():
    result=trim(sample(),'trade')
    assert 'roster_players' not in result
    assert 'outcomes' not in result
    assert 'history_status' not in result['comparison_players'][0]
    assert result['comparison_players'][0]['player_id']=='mine'


def test_roster_retains_weekly_evidence_and_selected_profile_is_complete():
    result=trim(sample(),'overview')
    assert result['roster_players'][0]['engine_weeks'][0]['points']==12
    selected=trim(sample(),'player',['other'])
    assert [p['player_id'] for p in selected['comparison_players']]==['other']
    assert selected['comparison_players'][0]['history_status']=='complete'


def test_compared_players_receive_details_without_enlarging_rest_of_catalog():
    result=trim(sample(),'players',['mine'])
    assert result['comparison_players'][0]['history_status']=='complete'
    assert 'history_status' not in result['comparison_players'][1]


def test_journal_receives_ownership_and_frozen_checkpoint_context():
    result=trim(sample(),'journal')
    assert result['league_id']=='L'
    assert result['roster_players'][0]['player_id']=='mine'


@pytest.mark.asyncio
async def test_lazy_player_detail_is_bound_to_catalog_checkpoint(monkeypatch):
    from src.api.routers import workspace
    async def view(*args,**kwargs):
        return {'status':'snapshot_available','generated_at':'new-checkpoint',
                'comparison_players':[{'player_id':'a','name':'A'}]}
    monkeypatch.setattr(workspace,'league_view',view)
    with pytest.raises(HTTPException) as error:
        await workspace.detailed_player('L','a',Response(),generated_at='old-checkpoint',db=None)
    assert error.value.status_code==409
    result=await workspace.detailed_player('L','a',Response(),generated_at='new-checkpoint',db=None)
    assert result.player_id=='a'


def test_trade_reader_skips_unrelated_adapters_and_only_details_selected_player(monkeypatch):
    from src.api.routers import workspace
    from copy import deepcopy
    data={'players':[{'player_id':'a','name':'A','decision_points':None,'roster_ids':[1]},
                     {'player_id':'b','name':'B','decision_points':0,'roster_ids':[]}],
          'rosters':[{'roster_id':1,'is_mine':True,'name':'Mine','player_ids':['a']}],
          'read_model':{'generated_at':'2026-10-28T00:00:00Z','expires_at':'2026-10-28T00:02:00Z'}}
    expected=trim(workspace.overview('L',deepcopy(data)),'trade')['comparison_players']
    def forbidden(*args,**kwargs):raise AssertionError('Unrequested adapter ran')
    for name in ('outcome_context','roster_context','strength_context','decision_context','engine_waiver_context'):
        monkeypatch.setattr(workspace,name,forbidden)
    detail=workspace.player_detail
    calls=[]
    def watched(row):
        calls.append(row['player_id'])
        return detail(row)
    monkeypatch.setattr(workspace,'player_detail',watched)
    actual=trim(workspace.tool_overview('L',data,'trade'),'trade')['comparison_players']
    assert calls==[]
    assert actual==expected
    assert actual[0]['points'] is None
    assert actual[1]['points']==0
    workspace.tool_overview('L',data,'trade',selected=['a'])
    assert calls==['a']


@pytest.mark.asyncio
async def test_tool_route_reads_one_checkpoint_without_legacy_overview_or_season_query(monkeypatch):
    from src.api.routers import workspace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    data={'players':[],'read_model':{'generated_at':'2026-10-28T00:00:00Z','expires_at':'2026-10-28T00:02:00Z'}}
    async def forbidden(*args,**kwargs):raise AssertionError('Unrequested route ran')
    read=AsyncMock(return_value=data)
    monkeypatch.setattr(workspace,'read',read)
    monkeypatch.setattr(workspace,'league_overview',forbidden)
    monkeypatch.setattr(workspace,'season_accuracy',forbidden)
    monkeypatch.setattr(workspace,'attach_protected',AsyncMock())
    monkeypatch.setattr(workspace,'attach_espn',AsyncMock())
    from src.services import availability_rates,schedule_strength
    monkeypatch.setattr(availability_rates,'attach',AsyncMock())
    monkeypatch.setattr(schedule_strength,'latest',AsyncMock(return_value=None))
    db=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(sport='nfl',platform='sleeper')))
    result=await workspace.league_view('L',Response(),tool='trade',db=db)
    assert result['status']=='snapshot_available'
    read.assert_awaited_once_with(db,'L')
