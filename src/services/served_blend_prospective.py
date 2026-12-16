"""Freeze the decision number actually published, without changing its recipe."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import uuid
from sqlalchemy import select
from config.settings import get_settings
from src.models.facts import Game
from src.models.sleeper import SleeperLeague, SleeperLeagueSnapshot
from src.services.forecast_evidence import digest
from src.services.roster_stat_prospective import publish
from src.services.fantasy_weekly_evidence import candidates, grade, grade_archive
from src.services.roster_stat_model import finite
from src.utils import archive_io

DIRECTORY = 'served-decision-forecasts'
OVERRIDE = {'status': 'owner_override', 'approved_at': '2026-12-15',
            'policy': 'per_position_engine_v2_weights_qb_wr_te_075_rb_050_where_eligible',
            'previous': {'approved_at': '2026-10-15', 'policy': 'fixed_half_provider_engine_v2_where_eligible'},
            'qualification': 'not_qualified_by_override'}


def freeze(data, now):
    players = {str(p['player_id']): p for p in data.get('players', [])}
    result = []
    for provider in candidates(data, now):
        player = players.get(provider['player_id'], {})
        if provider['week'] != data.get('week') or not finite(player.get('weekly_points')):
            continue
        engine = player.get('engine_v2') or {}
        blended = player.get('projection_source') == 'blend_provider_engine_v2'
        weight = player.get('engine_v2_weight') if blended else 0
        if blended and (not engine.get('version') or not finite(engine.get('week_points'))):
            continue
        # Save the published rounded decision itself, rather than reconstructing
        # it later from independently observed component forecasts.
        identity = {'recipe': data.get('recipe_version'), 'engine': engine.get('version') if blended else None,
                    'league_id': data['league_id'], 'game_id': provider['game_id'],
                    'player_id': provider['player_id'], 'scoring_hash': provider['scoring_hash'],
                    'scoring_contract_hash': provider.get('scoring_contract_hash'),
                    'weight': weight}
        result.append({**provider, 'id': digest(identity), 'capture_kind': 'actual_served_decision_v1',
                       'season': data.get('season'), 'published_generation': data.get('generated_at'),
                       'decision_recipe': data.get('recipe_version'), 'engine_version': engine.get('version') if blended else None,
                       'decision_points': player['weekly_points'], 'provider_points': provider['prediction']['points'],
                       'engine_points': engine.get('week_points') if blended else None,
                       'engine_weight': weight, 'projection_source': player.get('projection_source'),
                       'override': OVERRIDE if blended else None, 'provider_record': provider,
                       'availability_at_capture': player.get('game_availability'),
                       'conditional_on_playing': blended, 'serving_promoted': False})
    return result


async def execute(*, now=None, capture_only=False, grade_only=False):
    from src.db.client import get_worker_db
    from src.services.fantasy_read_model import read
    from src.services.projection_engine_prospective import summarize, evidence_breakdown, fit_weights
    now = now or datetime.now(timezone.utc)
    root = Path(get_settings().raw_archive_dir) / DIRECTORY
    statuses, written, rows = Counter(), 0, []
    reports = archive_io.files(root / 'reports')
    try:
        prior = archive_io.read_json(reports[-1]) if reports and not grade_only else {}
    except (OSError, ValueError, KeyError):
        prior = {}
        statuses['candidate_training_report_invalid'] += 1
    async with get_worker_db() as db:
        leagues = (await db.scalars(select(SleeperLeague).where(SleeperLeague.sport == 'nfl'))).all()
        for league in ([] if grade_only else leagues):
            data = await read(db, league.league_id)
            if data is None:
                statuses['missing_current_published_snapshot'] += 1
                continue
            for record in freeze(data, now):
                written += bool(publish(root / 'forecasts' / (record['id'] + '.json'), record))
                train = [r for r in prior.get('paired_rows', []) if r['league_id'] == record['league_id']
                         and r.get('engine_version') == record['engine_version'] and r.get('decision_recipe') == record['decision_recipe']
                         and r.get('capture_kind') == 'actual_served_decision_v1'
                         and finite(r.get('engine_component')) and (r.get('season') or 0, r['week']) < (record.get('season') or 0, record['week'])]
                if record['engine_weight'] and len({(r.get('season'), r['week']) for r in train}) >= 2 and prior.get('generated_at') and datetime.fromisoformat(prior['generated_at']) <= now:
                    fit = fit_weights([{**r, 'engine': r['engine_component']} for r in train])
                    weight = fit.get(record['position'])
                    if weight is not None:
                        candidate = {**record, 'id': digest({'candidate': record['id']}),
                            'capture_kind': 'frozen_position_weight_candidate_v1', 'engine_weight': weight,
                            'decision_points': round(weight * record['engine_points'] + (1 - weight) * record['provider_points'], 2),
                            'training_report_sha256': digest(prior), 'trained_at': now.isoformat(),
                            'training_weeks': sorted({r['week'] for r in train}), 'override': None,
                            'projection_source': 'unpromoted_frozen_weight_research'}
                        written += bool(publish(root / 'weight-candidates' / (candidate['id'] + '.json'), candidate))
        if capture_only:
            return {'status': 'captured_actual_served_decisions', 'new_captures': written, 'statuses': dict(statuses)}
        games, snapshots = {}, {}
        for path in [*archive_io.files(root / 'forecasts'), *archive_io.files(root / 'weight-candidates')]:
            record = archive_io.read_json(path)
            if record['game_id'] not in games:
                games[record['game_id']] = await db.get(Game, uuid.UUID(record['game_id']))
            game = games[record['game_id']]
            kind = 'historical_player_scores' if record['league_id'].startswith('espn:') else 'matchups'
            key = (record['league_id'], record['week'], kind)
            if key not in snapshots:
                snapshots[key] = await db.get(SleeperLeagueSnapshot, key)
            snapshot = snapshots[key]
            result = (grade_archive if kind == 'historical_player_scores' else grade)(record['provider_record'], game, snapshot)
            statuses[result['status']] += 1
            if result['status'] != 'graded_platform_total':
                continue
            rows.append({'league_id': record['league_id'], 'season': record['season'], 'week': record['week'],
                         'position': record['position'], 'game_id': record['game_id'], 'player_id': record['player_id'],
                         'actual': result['actual'], 'engine': record['decision_points'], 'sleeper': record['provider_points'],
                         'engine_error': abs(result['actual'] - record['decision_points']),
                         'sleeper_error': abs(result['actual'] - record['provider_points']),
                         'engine_version': record['engine_version'], 'decision_recipe': record['decision_recipe'],
                         'capture_kind': record['capture_kind'], 'engine_component': record['engine_points'],
                         'provider': 'espn' if record['league_id'].startswith('espn:') else 'sleeper'})
    cohorts = defaultdict(list)
    for row in rows:
        cohorts[(row['provider'], row['engine_version'], row['decision_recipe'], row['capture_kind'])].append(row)
    report = {'generated_at': now.isoformat(), 'status': 'actual_served_prospective_research',
              'new_captures': written, 'statuses': dict(statuses), 'override': OVERRIDE,
              'paired_rows': rows,
              'cohorts': [{'provider': p, 'engine_version': v, 'decision_recipe': recipe, 'capture_kind': kind,
                          'all_paired': summarize(group), **evidence_breakdown(group)}
                         for (p, v, recipe, kind), group in cohorts.items()], 'serving_promoted': False}
    publish(root / 'reports' / (now.strftime('%Y%m%dT%H%M%S%f') + '.json'), report)
    return report
