from copy import deepcopy
from src.api.routers import workspace
from src.services import trade_finder
from tests.test_trade_outlook import finder_data


def test_matchup_aggregates_do_not_depend_on_catalog_being_sent_to_browser():
    data={'roster_positions':['QB','DEF'],'matchup_rosters':{'mine':{'starters':['qb','0'],'points':0}},
          'players':[{'player_id':'qb','name':'QB','position':'QB','weekly_points':20,'decision_points':19,
                      'engine':{'status':'research','week_points':18}}],
          'outcome_simulation':{'status':'withheld','reason':'starter_blockers','blockers':[{'player_id':'0','name':'0','reason':'unknown_player'}]},
          'read_model':{'generated_at':'2026-10-28T00:00:00Z','expires_at':'2026-10-28T00:02:00Z'}}
    view=workspace.tool_overview('L',data,'today')
    assert view.comparison_players==[]
    assert view.matchup.mine.engine_offense_points==18 and view.matchup.mine.engine_offense_covered==1
    assert view.matchup.mine.provider_subtotal==20 and view.matchup.mine.provider_slots==2
    assert view.matchup.mine.pregame_points is None and view.outcomes.win_probability is None
    assert view.outcomes.blockers==['Your DEF slot is empty; select a starter on your fantasy platform']


def test_trade_finder_discloses_same_prefix_when_known_later_kickoff_is_unannounced():
    data=finder_data()
    for p in data['players']:
        p['next_games']=[{'id':'future','week':8,'status':'scheduled','kickoff':None}]
    result=trade_finder.find(data)
    assert result['status']=='research' and result['rows']
    assert result['requested_weeks']==[6,7,8] and result['evaluated_weeks']==[6,7]
    assert result['excluded_weeks']==[8] and result['horizon_scope']=='covered_prefix_not_full_ros'
    assert all(r['weeks']==2 for r in result['rows'])
    assert {r['reason'] for r in result['coverage_blockers']}=={'kickoff_not_announced'}
    data['players'][0]['engine']['weeks']=[{'week':7,'points':22}]
    assert trade_finder.find(data)['status']=='incomplete_coverage'  # earlier ordinary gap is never skipped


def test_no_covered_prefix_never_emits_trades_and_never_drop_is_respected():
    data=finder_data()
    data['players'][1]['never_drop']=True
    assert not any(r['give_id']=='qb2' for r in trade_finder.find(data)['rows'])
    data=finder_data()
    for p in data['players']:
        p['next_games']=[{'id':'current','week':6,'status':'scheduled','kickoff':None}]
        p['engine']['weeks']=[{'week':7,'points':10}]
    # With no forecast at the initial requested week, missing ordinary coverage
    # still withholds; no zero-imputed player can become an attractive trade.
    data['players'][0]['engine']['weeks']=[{'week':6,'points':22},{'week':7,'points':22}]
    result=trade_finder.find(data)
    assert result['status']=='incomplete_coverage' and result['rows']==[]


def test_specialist_schedule_wiring_preserves_unknown_kickoff_and_separate_engine():
    player={'player_id':'K','position':'K','engine':{'status':'position_not_modeled'},
            'specialist_ros_research':{'status':'research_candidate','points':8.5,'remaining_games':2,
                'horizon_status':'complete_schedule_unknown_kickoffs','conditional_ros_points':17,'scope':'research','games':7},
            'next_games':[{'id':'g1','week':8,'kickoff':'2026-11-01T18:00:00Z','status':'scheduled'},
                          {'id':'g2','week':17,'kickoff':None,'status':'scheduled'}]}
    detail=workspace.player_detail(player)
    assert detail.engine_week_points is None and detail.points is None
    assert detail.specialist_ros_research.weeks[1].kickoff is None
    assert detail.specialist_ros_research.weeks[1].points==8.5
    assert detail.specialist_ros_research.serving_promoted is False
    duplicate=deepcopy(player);duplicate['next_games'][1]['week']=8
    assert workspace.player_detail(duplicate).specialist_ros_research.weeks==[]


def test_empty_slot_offers_only_owned_available_unstarted_bench_options():
    valid={'player_id':'CIN','name':'Cincinnati','position':'DEF','decision_points':8,'locked':False,'roster_ids':[4]}
    players=[valid,{**valid,'player_id':'IR','_reserve_slot':'IR'},
             {**valid,'player_id':'other','roster_ids':[5]},
             {**valid,'player_id':'started','locked':True},
             {**valid,'player_id':'out','injury_status':'OUT'}]
    data={'roster_positions':['DEF'],'matchup_rosters':{'mine':{'roster_id':4,'starters':['0']}},
          'rosters':[{'roster_id':4,'player_ids':[p['player_id'] for p in players]}]}
    matchup,_=workspace.decision_context(data,{p['player_id']:p for p in players},[])
    assert [p.player_id for p in matchup.mine.empty_slot_options[0].candidates]==['CIN']
    assert data['matchup_rosters']['mine']['starters']==['0']  # inspection never submits a lineup
