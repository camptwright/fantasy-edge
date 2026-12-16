import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from src.services import nba_prop_evidence as E
from src.services import nba_availability as A
from src.services.projection_engine_prospective import position_weight_candidate

NOW = datetime(2026, 10, 28, 14, tzinfo=timezone.utc)


def row():
    return {'game_id': 'g', 'player_id': 'p', 'stat': 'points', 'game_time': (NOW + timedelta(hours=1)).isoformat(),
            'line': 20.5, 'engine': {'model_identity': {'version':'v', 'artifact_sha256':'a'},
                'mean_unrounded': 21.123456789, 'over_probability_unrounded': .5123456789, 'minutes_unrounded': 30.1234},
            'offers':[{'book':'pinnacle','quote_id':'q1','line':20.5,'over':-110,'under':-110,'observed_at':NOW.isoformat()}]}


def test_freeze_keeps_exact_model_probabilities_and_real_quote_identity(tmp_path):
    board = {'rows':[row()]}
    assert E.freeze(board, NOW, root=tmp_path) == 1
    board['rows'][0]['engine']['mean_unrounded'] = 99
    assert E.freeze(board, NOW, root=tmp_path) == 0
    record = json.loads(next((tmp_path / E.DIRECTORY / 'forecasts').glob('*.json')).read_text())
    assert record['model']['mean'] == 21.123456789
    assert record['model']['over_probability'] == .5123456789
    assert record['quotes'][0]['quote_id'] == 'q1'
    assert not record['quotes'][0]['settlement_binding']['ready']


def record():
    return {'id':'f','game_id':'g','game_time':(NOW+timedelta(hours=1)).isoformat(),'captured_at':NOW.isoformat(),
            'stat':'points','line':20.5,'model_identity':{'version':'v'},
            'model':{'mean':21.12345,'over_probability':.6,'minutes':32},'no_vig_market_over':.5}


def game():
    return SimpleNamespace(id='g',status='final',game_time=NOW+timedelta(hours=1))


def test_grader_rechecks_corrections_participation_and_final_stat():
    r=record()
    assert E.grade(r,game(),{'points':30})['status']=='missing_participation'
    assert E.grade(r,game(),{'minutes':0,'points':0})['status']=='did_not_play'
    assert E.grade(r,game(),{'minutes':32,'points':30},disputed=True)['status']=='pending_provider_correction'
    assert E.grade(r,game(),{'minutes':32,'points':30})['binary_outcome']==1
    assert E.grade(r,game(),{'minutes':32,'points':20})['binary_outcome']==0


def test_pushes_and_unmodelled_push_probability_are_not_binary_losses():
    r={**record(),'line':20}
    assert E.grade(r,game(),{'minutes':32,'points':20})['status']=='push_observation'
    assert E.grade(r,game(),{'minutes':32,'points':21})['status']=='integer_line_stat_observation'


def test_official_parser_keeps_multiline_context_and_not_submitted():
    widths=(16,18,14,28,30,18)
    def line(*parts): return ''.join(p.ljust(w) for p,w in zip(parts,widths))+parts[-1]
    header=line('Game Date','Game Time','Matchup','Team','Player Name','Current Status','Reason')
    text='\n'.join([header,line('10/28/2026','07:00 (ET)','CHA@DET','Charlotte Hornets','Player, Example','Out','Injury/Illness - Knee'),
        line('','','','','','','Soreness'),line('','','','Detroit Pistons','NOT YET SUBMITTED','','')])
    parsed=A.parse_layout(text)
    assert parsed[0]['status']=='OUT' and parsed[0]['reason'].endswith('Soreness')
    assert parsed[1]['matchup']=='CHA@DET' and parsed[1]['status']=='NOT_YET_SUBMITTED'


def test_official_binding_requires_unique_player_on_exact_team_and_event():
    teams=[SimpleNamespace(id='a',nflverse_abbr='CHA',name='Charlotte Hornets'),SimpleNamespace(id='h',nflverse_abbr='DET',name='Detroit Pistons')]
    g=SimpleNamespace(id='g',game_time=NOW,away_team_id='a',home_team_id='h')
    p=SimpleNamespace(id='p',full_name='Example Player',current_team_id='a')
    r={'matchup':'CHA@DET','date':'10/28/2026','team':'Charlotte Hornets','player':'Player, Example','status':'OUT'}
    assert A.bind([r],[g],teams,[p])[0][0]['player_id']=='p'
    assert A.bind([r],[g],teams,[p,p])[0]==[]
    assert A.bind([{**r,'matchup':'DET@CHA'}],[g],teams,[p])[0]==[]
    assert A.name('Udeh, Jr., Ernest')==A.name('Ernest Udeh Jr.')
    assert A.name('Williams III, Robert')==A.name('Robert Williams III')


def test_minutes_are_sensitivity_assumptions_not_injury_return_forecasts():
    scenarios=A.minute_scenarios({'minutes':32,'points':24},'points',20.5,lambda *a:.5,{'status':'QUESTIONABLE'})
    assert [r['minutes'] for r in scenarios]==[24,32,36.8]
    assert all(r['conditional_on_playing'] for r in scenarios)


def test_expanding_window_never_learns_from_later_outcomes():
    def r(w,actual):return {'season':2026,'week':w,'position':'QB','sleeper':10.,'engine':20.,'actual':actual,
                           'game_id':str(w),'player_id':'p','league_id':'L','sleeper_error':abs(10-actual),'engine_error':abs(20-actual)}
    out=position_weight_candidate([r(8,10),r(9,10),r(10,20),r(11,20)])
    assert out['folds'][0]['weights']['QB']==0
    assert out['folds'][0]['test_week']==10
    assert all(t['week'] < fold['test_week'] for fold in out['folds'] for t in fold['training_weeks'])


@pytest.mark.asyncio
async def test_regrading_appends_correction_revision_without_editing_forecast(tmp_path,monkeypatch):
    import uuid
    from contextlib import asynccontextmanager
    from src.db import client
    gid,pid=uuid.uuid4(),uuid.uuid4()
    r=row();r['game_id']=str(gid);r['player_id']=str(pid)
    E.freeze({'rows':[r]},NOW,root=tmp_path)
    path=next((tmp_path/E.DIRECTORY/'forecasts').glob('*.json'))
    original=path.read_bytes()
    outcome={'points':25,'pending':False}
    class DB:
        async def scalars(self,query):
            if query.column_descriptions[0]['entity'] is E.Game:
                values=[SimpleNamespace(id=gid,status='final',game_time=NOW+timedelta(hours=1))]
            else:
                values=[SimpleNamespace(game_id=gid,player_id=pid,stat_type=k,value=v) for k,v in [('minutes',32),('points',outcome['points'])]]
            return SimpleNamespace(all=lambda:values)
        async def execute(self,query):
            return SimpleNamespace(all=lambda:[(gid,pid)] if outcome['pending'] else [])
    @asynccontextmanager
    async def database():yield DB()
    monkeypatch.setattr(client,'get_worker_db',database)
    monkeypatch.setattr(E,'get_settings',lambda:SimpleNamespace(raw_archive_dir=str(tmp_path)))
    first=await E.execute(now=NOW+timedelta(days=1))
    assert first['grades'][0]['binary_outcome']==1
    outcome['points']=20
    second=await E.execute(now=NOW+timedelta(days=2))
    assert second['grades'][0]['binary_outcome']==0
    outcome['pending']=True
    third=await E.execute(now=NOW+timedelta(days=3))
    assert third['grades'][0]['status']=='pending_provider_correction'
    assert path.read_bytes()==original
    assert len(list((tmp_path/E.DIRECTORY/'grades'/path.stem).glob('*.json')))==3
