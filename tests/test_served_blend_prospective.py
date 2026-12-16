import asyncio
from datetime import datetime, timedelta, timezone
from src.services.served_blend_prospective import freeze


def test_freeze_actual_published_decision_separates_provider_engine_and_override():
    now = datetime(2026, 10, 28, tzinfo=timezone.utc)
    player = {'player_id':'p', 'position':'WR', 'weekly_points':13.33,
        'projection_source':'blend_provider_engine_v2', 'engine_v2_weight':.75, 'engine_v2':{'version':'v', 'week_points':16.66},
        'weekly_evidence':{'status':'pregame_provider_projection','points':10.,'week':8,'observed_at':now.isoformat(),'source':'sleeper'},
        'next_games':[{'id':'g','week':8,'kickoff':(now+timedelta(hours=24)).isoformat()}]}
    lab = {'status':'candidate','coverage':{'stale_inputs':False}, 'players':[player], 'week':8, 'season':2026,
           'scoring_settings':{'rec':1}, 'scoring_contract_hash':'c', 'league_id':'L','recipe_version':'r','generated_at':now.isoformat()}
    record=freeze(lab,now)[0]
    assert (record['decision_points'],record['provider_points'],record['engine_points'])==(13.33,10.,16.66)
    assert record['engine_weight']==.75 and record['override']['status']=='owner_override'
    assert record['provider_record']['scoring_contract_hash']=='c'
    player['projection_source']='provider';player['weekly_points']=10.
    fallback=freeze(lab,now)[0]
    assert fallback['engine_weight']==0 and fallback['override'] is None
    assert fallback['id']!=record['id']


def test_new_research_task_uses_separate_event_loop_on_second_execution(monkeypatch):
    from src.scheduler.audit_work import capture_served_decisions
    from src.services import served_blend_prospective
    loops=[]
    async def execute(**kwargs):
        loops.append(asyncio.get_running_loop())
        return {'status':'captured'}
    monkeypatch.setattr(served_blend_prospective,'execute',execute)
    assert capture_served_decisions.run()['status']=='captured'
    assert capture_served_decisions.run()['status']=='captured'
    assert loops[0] is not loops[1]
