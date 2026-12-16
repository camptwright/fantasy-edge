"""A bounded journal of material input changes, separate from fantasy forecasts."""
from datetime import datetime, timezone
from math import isfinite
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from src.models.governance import DerivedCheckpoint
from src.models.sleeper import SleeperLeague
from src.services.availability_status import normalize_status
from src.services.forecast_evidence import digest

PREFIX = 'personal_brief:'


def generation_time(value):
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return at if at.tzinfo else None
    except (TypeError, ValueError):
        return None


def number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def compact(data, prices=None):
    mine = [r for r in data.get('rosters', []) if r.get('is_mine') is True]
    own = set(map(str, mine[0].get('player_ids', []))) if len(mine) == 1 else set()
    preferences = set(map(str, data.get('never_drop', [])))
    moves = data.get('waiver_guidance', {}).get('rows', [])[:8]
    relevant = own | preferences | {str(r['add_id']) for r in moves if r.get('add_id')}
    owners = {}
    for r in data.get('rosters', []):
        for pid in r.get('player_ids', []): owners.setdefault(str(pid), []).append(str(r['roster_id']))
    price_rows = {str(r['player_id']): r for r in (prices or {}).get('players', [])}
    players = {}
    for p in data.get('players', []):
        pid = str(p['player_id'])
        price = price_rows.get(pid, {})
        players[pid] = {'name': p.get('name', pid), 'on_your_roster': pid in own, 'relevant': pid in relevant,
            'never_drop': pid in preferences, 'projection': p.get('decision_points') if number(p.get('decision_points')) else None,
            'projection_source': p.get('decision_source', 'unknown'),
            'projection_observed_at': p.get('weekly_evidence', {}).get('observed_at'),
            'designation': normalize_status(p.get('injury_status')),
            'designation_observed_at': data.get('input_timestamps', {}).get('player_metadata'),
            'event_status': p.get('game_availability', {}).get('status'),
            'event_observed_at': p.get('game_availability', {}).get('observed_at'),
            'owners': sorted(owners.get(pid, [])),
            'market_index': price.get('value') if number(price.get('value')) else None,
            'market_observed_at': (prices or {}).get('captured_at'), 'market_format': (prices or {}).get('format')}
    return {'generation': data['generated_at'], 'season': data.get('season'), 'week': data.get('week'),
            'scoring_hash': data.get('scoring_contract_hash'), 'players': players,
            'price_coverage': (prices or {}).get('status', 'not_collected')}


def meaningful(before, after):
    changes = []
    if any(before.get(k) != after.get(k) for k in ('season', 'week', 'scoring_hash')): return changes
    for pid in sorted(before['players'].keys() & after['players'].keys()):
        a, b = before['players'][pid], after['players'][pid]
        if not (a.get('relevant') or b.get('relevant')): continue
        fields = []
        def field(kind, old, new, observed):
            fields.append({'kind': kind, 'before': old, 'after': new, 'observed_at': observed})
        if a['projection'] is None or b['projection'] is None:
            if a['projection'] != b['projection']:
                field('projection_coverage', a['projection'], b['projection'], b['projection_observed_at'])
        elif abs(b['projection']-a['projection']) >= max(1.0, abs(a['projection'])*.1):
            field('projection', a['projection'], b['projection'], b['projection_observed_at'])
        if a['designation'] != b['designation']:
            field('platform_designation', a['designation'], b['designation'], b['designation_observed_at'])
        if a['event_status'] != b['event_status']:
            field('event_report', a['event_status'], b['event_status'], b['event_observed_at'])
        if a['owners'] != b['owners']:
            field('ownership', a['owners'], b['owners'], after['generation'])
        if a['never_drop'] != b['never_drop']:
            field('never_drop_preference', a['never_drop'], b['never_drop'], after['generation'])
        if (a.get('market_format') == b.get('market_format') and number(a['market_index']) and number(b['market_index'])
                and abs(b['market_index']-a['market_index']) >= max(25, abs(a['market_index'])*.05)):
            field('market_index', a['market_index'], b['market_index'], b['market_observed_at'])
        if fields:
            changes.append({'player_id': pid, 'name': b['name'], 'never_drop': b['never_drop'],
                'on_your_roster': b['on_your_roster'], 'fields': fields,
                'interpretation': 'Observed input changes; no causal explanation or new recommendation inferred.'})
    return sorted(changes, key=lambda r: (not r['on_your_roster'], not r['never_drop'], r['player_id']))


def transition(previous, current):
    """Small movements accumulate against the last material baseline."""
    if previous is None:
        cursor = digest(current)
        return {'schema_version': 1, 'generation': current['generation'], 'cursor': cursor,
                'baseline': current, 'current': current, 'events': []}
    if generation_time(current['generation']) <= generation_time(previous['generation']): return previous
    old = previous['baseline']
    changed_cohort = any(old.get(k) != current.get(k) for k in ('season', 'week', 'scoring_hash'))
    changes = meaningful(old, current)
    if not changes and not changed_cohort:
        return {**previous, 'generation': current['generation'], 'current': current}
    cursor = digest(current)
    event = {'from_cursor': previous['cursor'], 'to_cursor': cursor, 'generation': current['generation'],
             'changes': changes, 'baseline_reset': changed_cohort}
    return {**previous, 'generation': current['generation'], 'cursor': cursor, 'baseline': current, 'current': current,
            'events': (previous['events']+[event])[-128:]}


def brief(payload, *, generation, since=None):
    expected = generation_time(generation)
    if not payload or expected is None or generation_time(payload.get('generation')) != expected:
        return {'status': 'awaiting_generation', 'generation': generation, 'changes': [], 'cursor': None}
    base = {'generation': generation, 'cursor': payload['cursor'], 'changes': [],
            'price_coverage': payload['current'].get('price_coverage'), 'scope': 'input_changes_not_new_advice'}
    if since is None: return {**base, 'status': 'baseline_saved'}
    if since == payload['cursor']: return {**base, 'status': 'no_material_changes'}
    events = payload['events']
    start = next((i for i, e in enumerate(events) if e['from_cursor'] == since), None)
    if start is None: return {**base, 'status': 'earlier_visit_outside_retained_history'}
    by_player = {}
    reset = False
    for event in events[start:]:
        if event['baseline_reset']:
            by_player.clear(); reset = True
        for change in event['changes']:
            item = by_player.setdefault(change['player_id'], {**change, 'fields': []})
            item.update({k: v for k, v in change.items() if k != 'fields'})
            for field in change['fields']:
                prior = next((f for f in item['fields'] if f['kind'] == field['kind']), None)
                if prior: prior.update({'after': field['after'], 'observed_at': field['observed_at']})
                else: item['fields'].append(dict(field))
    changes = [{**r, 'fields': [f for f in r['fields'] if f['before'] != f['after']]} for r in by_player.values()]
    changes = [r for r in changes if r['fields']]
    return {**base, 'status': 'changed' if changes else 'new_week_or_rules_baseline' if reset else 'no_material_changes',
            'changes': changes[:8], 'total_changed_players': len(changes)}


async def observe(db, data):
    """Called after core publication commits; failures cannot invalidate that publication."""
    if not data or data.get('status') != 'candidate' or data.get('coverage', {}).get('stale_inputs', True):
        return {'status': 'ineligible_snapshot'}
    name = PREFIX+data['league_id']
    await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:name,0))'), {'name': name})
    previous = await db.get(DerivedCheckpoint, name)
    prices = None
    league = await db.get(SleeperLeague, data['league_id'])
    if league:
        from src.services.fantasy_market import cohort, snapshot
        params = cohort(league, len(data.get('rosters', [])))
        market = snapshot(params, now=datetime.fromisoformat(data['generated_at']))
        if market:
            field = league.platform+'_id'
            seen = {}; ambiguous = set()
            for row in market.get('rows', []):
                pid = row.get(field)
                if pid in seen: ambiguous.add(pid)
                seen[pid] = row
            prices = {'status': 'observed', 'captured_at': market['captured_at'], 'format': params,
                'players': [{'player_id': pid, 'value': row.get('value')} for pid, row in seen.items() if pid and pid not in ambiguous]}
    prior = previous.payload if previous and digest(previous.payload) == previous.digest else None
    payload = transition(prior, compact(data, prices))
    values = {'name': name, 'payload': payload, 'digest': digest(payload), 'updated_at': datetime.now(timezone.utc)}
    statement = insert(DerivedCheckpoint).values(**values)
    await db.execute(statement.on_conflict_do_update(index_elements=['name'], set_={
        'payload': statement.excluded.payload, 'digest': statement.excluded.digest, 'updated_at': statement.excluded.updated_at}))
    await db.commit()
    return {'status': 'observed', 'generation': payload['generation']}


async def read(db, league_id, generation, since=None):
    row = await db.get(DerivedCheckpoint, PREFIX+league_id)
    payload = row.payload if row and digest(row.payload) == row.digest else None
    return brief(payload, generation=generation, since=since)
