"""Read-only usefulness observations, distinct from process reachability."""
from datetime import datetime, timezone
from sqlalchemy import text


async def query_statistics(db):
    available=await db.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements')"))
    if not available:return {'status':'extension_not_installed'}
    try:
        async with db.begin_nested():
            rows=(await db.execute(text('''SELECT queryid::text AS query_id, calls,
                round(total_exec_time::numeric,2) AS total_exec_ms,
                round(mean_exec_time::numeric,2) AS mean_exec_ms, rows,
                shared_blks_hit, shared_blks_read
                FROM pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
                ORDER BY total_exec_time DESC LIMIT 5'''))).mappings().all()
        return {'status':'available','top_queries':[dict(r) for r in rows],
                'scope':'Cumulative since PostgreSQL statistics reset; query text and parameters omitted.'}
    except Exception:
        return {'status':'not_preloaded_or_unavailable'}


async def collect(db):
    from src.services.publication_admission import readiness
    from src.services.runtime_history import status as runtime_status
    from src.services.forecast_evidence import capture_status
    from src.services.sealed_source_cache import diagnostics
    runtime=await runtime_status(db)
    latest=runtime.get('latest') or {}
    queues=latest.get('queues') or {}
    publication=queues.get('publication') or {}
    return {'sampled_at':datetime.now(timezone.utc).isoformat(),
        'fantasy':await readiness(db),'forecast_capture':await capture_status(db),
        'source_recipe_cache':diagnostics(),
        'queue_observation':{'status':runtime['status'],'observed_at':latest.get('at'),
            'age_seconds':runtime.get('age_seconds'),'waiting':queues.get('waiting'),
            'publication':{k:(publication.get(k) or [])[:12] if k=='events' else publication.get(k)
                for k in ('jobs','events','max_recent_wait_seconds','oldest_queued_age_seconds')}},
        'database':await query_statistics(db),
        'scope':'Snapshot usability is sampled now; queue evidence is the dated observer snapshot. Missing evidence is unknown, never zero.'}


def prometheus(payload):
    lines=['# HELP fantasy_edge_snapshot_valid Whether each configured fantasy snapshot is currently usable.',
           '# TYPE fantasy_edge_snapshot_valid gauge']
    fantasy=payload['fantasy']
    for row in fantasy['leagues']:
        # IDs originate in synced DB rows, still escape Prometheus label syntax.
        label=str(row['league_id']).replace('\\','\\\\').replace('"','\\"').replace('\n','\\n')
        lines.append(f'fantasy_edge_snapshot_valid{{league="{label}"}} {int(row["valid"])}')
    lines+=['# TYPE fantasy_edge_snapshot_configured gauge',f'fantasy_edge_snapshot_configured {fantasy["configured_leagues"]}']
    queue=payload['queue_observation']
    for name,value in (('queue_observation_age_seconds',queue.get('age_seconds')),
                       ('capture_age_seconds',payload['forecast_capture'].get('age_seconds')),
                       ('publication_oldest_queued_age_seconds',(queue.get('publication') or {}).get('oldest_queued_age_seconds')
                        if queue['status']=='current' else None)):
        if type(value) in (int,float):lines.extend([f'# TYPE fantasy_edge_{name} gauge',f'fantasy_edge_{name} {value}'])
    # An unknown/stale broker observation must not look like zero queue load.
    if queue['status']=='current':
        lines.append('# TYPE fantasy_edge_queue_waiting gauge')
        for key in ('celery','evaluation','freshness','presentation'):
            value=(queue.get('waiting') or {}).get(key)
            if type(value) is int:lines.append(f'fantasy_edge_queue_waiting{{queue="{key}"}} {value}')
    return '\n'.join(lines)+'\n'
