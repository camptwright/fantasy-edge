"""Small read-only summaries of immutable research reports; no provider calls."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from config.settings import get_settings
from src.utils import archive_io


def latest(directory, now):
    paths = archive_io.files(directory)
    if not paths: return {'status': 'no_report_yet'}
    try:
        report = archive_io.read_json(paths[-1])
        at = datetime.fromisoformat(report.get('generated_at') or report['observed_at'])
        if at.tzinfo is None or at > now: return {'status': 'invalid_report_time'}
        return {**report, 'report_fresh': now - at <= timedelta(hours=36)}
    except (ValueError, KeyError, OSError, TypeError): return {'status': 'report_unreadable'}


def read(*, root=None, now=None):
    from src.services.nba_prop_engine import identity
    from src.services.projection_engine_v2_prospective import version
    from src.services.served_blend_prospective import OVERRIDE
    now = now or datetime.now(timezone.utc)
    root = Path(root or get_settings().raw_archive_dir)
    served = latest(root / 'served-decision-forecasts' / 'reports', now)
    nba = latest(root / 'nba-prop-forecasts-v2' / 'reports', now)
    availability = latest(root / 'nba-official-availability' / 'reports', now)
    current = version()
    model = identity()
    return {'generated_at': now.isoformat(), 'serving_override': OVERRIDE,
        'served_decisions': {k: served.get(k) for k in ('status', 'generated_at', 'report_fresh', 'statuses')},
        'served_cohorts': [{k: c.get(k) for k in ('provider', 'engine_version', 'decision_recipe', 'capture_kind',
                'all_paired', 'by_position', 'by_week')} | {'current_model_version': c.get('engine_version') == current}
            for c in served.get('cohorts', [])],
        'nba': {k: nba.get(k) for k in ('status', 'generated_at', 'report_fresh', 'statuses', 'calibration', 'settlement_note')},
        'nba_model': model,
        'nba_availability': {**{k: availability.get(k) for k in ('status', 'observed_at', 'reported_at', 'source', 'source_sha256', 'unresolved_rows')},
                             'bound_rows': len(availability.get('rows', []))},
        'serving_promoted': False}
