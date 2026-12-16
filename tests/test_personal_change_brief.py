import copy
from src.services.personal_change_brief import compact, transition, brief
from src.services.personal_change_brief import observe, read


def data(generation='2026-10-28T12:00:00+00:00', **changes):
    value = {'generated_at': generation, 'season': '2026', 'week': 8, 'scoring_contract_hash': 'rules',
        'never_drop': ['a'], 'rosters': [{'roster_id': 1, 'is_mine': True, 'player_ids': ['a']},
                                     {'roster_id': 2, 'is_mine': False, 'player_ids': ['b']}],
        'players': [{'player_id': 'a', 'name': 'A', 'decision_points': 10, 'injury_status': None,
                     'weekly_evidence': {'observed_at': generation}},
                    {'player_id': 'b', 'name': 'B', 'decision_points': 40, 'injury_status': None}],
        'input_timestamps': {'player_metadata': generation}}
    value.update(changes)
    return value


def test_material_projection_changes_accumulate_without_every_refresh_becoming_an_alert():
    start = transition(None, compact(data()))
    for i in range(1, 3):
        d = data(f'2026-10-28T12:0{i}:00+00:00')
        d['players'][0]['decision_points'] = 10+i*.4
        start = transition(start, compact(d))
    assert start['events'] == []
    since = start['cursor']
    d = data('2026-10-28T12:03:00+00:00'); d['players'][0]['decision_points'] = 11.2
    updated = transition(start, compact(d))
    result = brief(updated, generation=d['generated_at'], since=since)
    assert result['status'] == 'changed'
    assert result['changes'][0]['fields'][0]['before'] == 10
    assert result['changes'][0]['fields'][0]['after'] == 11.2
    assert result['changes'][0]['never_drop']
    assert brief(updated, generation='wrong', since=since)['status'] == 'awaiting_generation'


def test_dated_status_ownership_and_preference_changes_are_observations_not_explanations():
    first = transition(None, compact(data()))
    d = data('2026-10-28T12:01:00+00:00', never_drop=[])
    d['players'][0]['injury_status'] = 'INJURY_RESERVE'
    d['rosters'][0]['player_ids'] = []
    d['rosters'][1]['player_ids'] = ['a', 'b']
    final = transition(first, compact(d))
    result = brief(final, generation=d['generated_at'], since=first['cursor'])
    changes = result['changes'][0]
    assert {f['kind'] for f in changes['fields']} == {'platform_designation', 'ownership', 'never_drop_preference'}
    assert next(f for f in changes['fields'] if f['kind'] == 'platform_designation')['after'] == 'IR'
    assert 'no causal explanation' in changes['interpretation']


def test_unrelated_roster_and_price_format_changes_do_not_generate_false_alerts():
    prices = {'captured_at': '2026-10-28T11:00:00Z', 'format': {'ppr': 1}, 'players': [{'player_id': 'a', 'value': 1000}]}
    first = transition(None, compact(data(), prices))
    d = data('2026-10-28T12:01:00+00:00'); d['players'][1]['decision_points'] = 60
    changed_prices = {**prices, 'format': {'ppr': .5}, 'players': [{'player_id': 'a', 'value': 2000}]}
    result = transition(first, compact(d, changed_prices))
    assert not result['events']
    changed_prices = {**prices, 'players': [{'player_id': 'a', 'value': 1100}]}
    result = transition(first, compact(d, changed_prices))
    assert result['events'][0]['changes'][0]['fields'][0]['kind'] == 'market_index'


def test_cross_week_results_and_unknown_cursors_reset_without_inventing_a_change():
    first = transition(None, compact(data()))
    d = data('2026-10-29T12:00:00+00:00', week=9)
    final = transition(first, compact(d))
    assert brief(final, generation=d['generated_at'], since=first['cursor'])['status'] == 'new_week_or_rules_baseline'
    assert brief(final, generation=d['generated_at'], since='f'*64)['status'] == 'earlier_visit_outside_retained_history'
    assert brief(final, generation=d['generated_at'])['status'] == 'baseline_saved'
    assert transition(final, compact(data())) == final
    assert brief(first, generation='2026-10-28T12:00:00Z')['status'] == 'baseline_saved'
    assert brief(first, generation='2026-10-28T12:00:00Z')['generation'] == '2026-10-28T12:00:00Z'


async def test_observation_persists_outside_prediction_checkpoint_and_is_generation_bound(db):
    from sqlalchemy import text
    before = await db.scalar(text('SELECT revision FROM fantasy_input_revision WHERE id=1'))
    first = {**data(), 'league_id': 'L', 'status': 'candidate', 'coverage': {'stale_inputs': False}}
    await observe(db, first)
    initial = await read(db, 'L', first['generated_at'])
    assert initial['status'] == 'baseline_saved'
    second = copy.deepcopy(first); second['generated_at'] = '2026-10-28T12:01:00+00:00'
    second['players'][0]['decision_points'] = 14
    await observe(db, second)
    result = await read(db, 'L', second['generated_at'], initial['cursor'])
    assert result['status'] == 'changed' and result['changes'][0]['fields'][0]['after'] == 14
    assert (await read(db, 'L', first['generated_at']))['status'] == 'awaiting_generation'
    assert await db.scalar(text('SELECT revision FROM fantasy_input_revision WHERE id=1')) == before
