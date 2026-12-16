"""Versioned real-line forecasts and repeatable correction-aware research grading."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import uuid
from statistics import fmean
from sqlalchemy import select
from config.settings import get_settings
from src.models.facts import Game, PlayerGameStat
from src.models.governance import ResultCorrection
from src.services.forecast_evidence import digest
from src.services.roster_stat_prospective import publish
from src.services.nba_prop_engine import COMBOS
from src.services.settlement_binding import bind
from src.utils import archive_io
from src.utils.odds_math import remove_vig_two_way

DIRECTORY = 'nba-prop-forecasts-v2'


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def freeze(board, now, *, root=None):
    directory = Path(root or get_settings().raw_archive_dir) / DIRECTORY / 'forecasts'
    written = 0
    for row in board.get('rows', []):
        model = row.get('engine') or {}
        identity = model.get('model_identity') or {}
        tip = datetime.fromisoformat(row['game_time'])
        if not now < tip <= now + timedelta(minutes=90) or not identity.get('version'):
            continue
        mean, p = model.get('mean_unrounded'), model.get('over_probability_unrounded')
        if not finite(mean) or not finite(p) or not 0 <= p <= 1:
            continue
        quotes, fair = [], []
        for offer in row.get('offers', []):
            if offer.get('line') != row['line'] or not offer.get('quote_id'):
                continue
            try:
                observed = datetime.fromisoformat(offer['observed_at'])
                if not timedelta(0) <= now - observed <= timedelta(hours=12): continue
            except (KeyError, ValueError, TypeError): continue
            if all(type(offer.get(s)) is int and abs(offer[s]) >= 100 for s in ('over', 'under')):
                fair.append(remove_vig_two_way(offer['over'], offer['under'])[0])
            contract = {'book': offer['book'], 'product': 'unverified', 'jurisdiction': 'unverified',
                        'sport': 'nba', 'market': row['stat'], 'quote_id': offer['quote_id'], 'captured_at': now.isoformat()}
            quotes.append({**offer, 'settlement_binding': bind(contract)})
        if not quotes or not fair: continue
        key = digest({'version': identity['version'], 'game': row['game_id'], 'player': row['player_id'],
                      'stat': row['stat'], 'line': row['line']})
        payload = {'id': key, 'schema': 2, 'sport': 'nba', 'game_id': row['game_id'], 'player_id': row['player_id'],
                   'stat': row['stat'], 'line': row['line'], 'game_time': row['game_time'], 'captured_at': now.isoformat(),
                   'model_identity': identity, 'model': {'mean': mean, 'over_probability': p,
                       'minutes': model.get('minutes_unrounded'), 'availability': model.get('availability'),
                       'role_evidence': model.get('role_evidence'),
                       'minutes_scenarios': model.get('minutes_scenarios')},
                   'no_vig_market_over': fmean(fair), 'quotes': quotes,
                   'settlement_status': 'unverified_rules', 'conditional_on_playing': True, 'serving_promoted': False}
        written += bool(publish(directory / (key + '.json'), payload))
    return written


def grade(record, game, values, *, disputed=False):
    base = {'id': record['id'], 'game_id': record['game_id'], 'stat': record['stat'],
            'model_version': record['model_identity']['version'], 'minutes': record['model'].get('minutes'),
            'settlement_status': 'unverified_rules', 'serving_promoted': False}
    if game is not None and game.status in ('canceled', 'cancelled', 'postponed'):
        return {**base, 'status': 'event_not_completed', 'settlement_status': 'requires_book_void_rule'}
    if game is None or game.status != 'final': return {**base, 'status': 'awaiting_final'}
    if str(game.id) != record['game_id'] or not game.game_time or datetime.fromisoformat(record['game_time']) != game.game_time:
        return {**base, 'status': 'event_binding_changed'}
    if datetime.fromisoformat(record['captured_at']) >= game.game_time: return {**base, 'status': 'invalid_capture_time'}
    if disputed: return {**base, 'status': 'pending_provider_correction'}
    if not finite(values.get('minutes')): return {**base, 'status': 'missing_participation'}
    if values['minutes'] <= 0:
        return {**base, 'status': 'did_not_play', 'binary_outcome': None,
                'settlement_status': 'requires_book_rule_for_dnp_void'}
    parts = COMBOS.get(record['stat'], (record['stat'],))
    if not all(finite(values.get(s)) for s in parts): return {**base, 'status': 'missing_final_stat'}
    actual = sum(values[s] for s in parts)
    if actual == record['line']:
        return {**base, 'status': 'push_observation', 'actual': actual, 'binary_outcome': None,
                'settlement_status': 'requires_book_push_rule'}
    hit = int(actual > record['line'])
    p, market = record['model']['over_probability'], record['no_vig_market_over']
    if record['line'] == int(record['line']):
        return {**base, 'status': 'integer_line_stat_observation', 'actual': actual,
                'absolute_error': abs(actual - record['model']['mean']),
                'calibration_blocker': 'model_has_no_push_probability_for_integer_line'}
    return {**base, 'status': 'graded_stat_observation', 'actual': actual, 'binary_outcome': hit,
            'model_brier': (p - hit) ** 2, 'market_brier': (market - hit) ** 2,
            'model_probability': p, 'market_probability': market,
            'absolute_error': abs(actual - record['model']['mean'])}


async def execute(*, now=None):
    from src.db.client import get_worker_db
    now = now or datetime.now(timezone.utc)
    root = Path(get_settings().raw_archive_dir) / DIRECTORY
    results, statuses = [], Counter()
    records = [archive_io.read_json(path) for path in archive_io.files(root / 'forecasts')]
    game_ids = {uuid.UUID(r['game_id']) for r in records}
    player_ids = {uuid.UUID(r['player_id']) for r in records}
    async with get_worker_db() as db:
        games = {str(g.id): g for g in (await db.scalars(select(Game).where(Game.id.in_(game_ids)))).all()} if game_ids else {}
        final = {g.id for g in games.values() if g.status == 'final'}
        stats = defaultdict(dict)
        if final:
            all_stats = (await db.scalars(select(PlayerGameStat).where(PlayerGameStat.game_id.in_(final),
                PlayerGameStat.player_id.in_(player_ids)))).all()
            for s in all_stats: stats[(str(s.game_id), str(s.player_id))][s.stat_type] = s.value
            pending = set((str(g), str(p)) for g, p in (await db.execute(select(PlayerGameStat.game_id, PlayerGameStat.player_id)
                .join(ResultCorrection, PlayerGameStat.id == ResultCorrection.stat_id).where(
                    PlayerGameStat.game_id.in_(final), PlayerGameStat.player_id.in_(player_ids), ResultCorrection.status == 'pending'))).all())
        else: pending = set()
        for record in records:
            key = (record['game_id'], record['player_id'])
            result = grade(record, games.get(record['game_id']), stats.get(key, {}), disputed=key in pending)
            # A new content-addressed grade revision preserves every correction.
            path = root / 'grades' / record['id'] / (digest(result) + '.json')
            if not path.exists(): publish(path, result)
            statuses[result['status']] += 1
            results.append(result)
    cohorts = defaultdict(list)
    for r in results:
        if r['status'] == 'graded_stat_observation':
            tier = 'under_20' if (r.get('minutes') or 0) < 20 else '20_to_30' if r['minutes'] < 30 else '30_plus'
            cohorts[(r['model_version'], r['stat'], tier)].append(r)
    report = {'generated_at': now.isoformat(), 'status': 'prospective_real_quote_research',
              'legacy_game_captures': len(archive_io.files(root.parent / 'nba-prop-forecasts')),
              'legacy_grading_withheld_reason': 'Legacy captures lack exact model and quote identities; preserved without retrospective rebinding.',
              'statuses': dict(statuses), 'grades': results,
              'calibration': [{'model_version': v, 'stat': s, 'minutes_tier': tier, 'n': len(rs),
                  'model_brier': fmean(r['model_brier'] for r in rs), 'market_brier': fmean(r['market_brier'] for r in rs),
                  'observed_over_rate': fmean(r['binary_outcome'] for r in rs),
                  'model_probability_mean': fmean(r['model_probability'] for r in rs)} for (v, s, tier), rs in cohorts.items()],
              'settlement_note': 'Stat observations are research. Verified book/product/jurisdiction rules are required for financial settlement.',
              'serving_promoted': False}
    publish(root / 'reports' / (now.strftime('%Y%m%dT%H%M%S%f') + '.json'), report)
    return report
