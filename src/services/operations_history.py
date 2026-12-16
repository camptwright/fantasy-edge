"""Bounded durable operations observations; never logs tokens or raw URLs."""
from datetime import datetime,timezone
import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from config.settings import get_settings
from src.models.governance import DerivedCheckpoint
from src.services.forecast_evidence import digest,capture_status

NAME='operations-history'


def alerts(performance,capture,previous=None,publication=None,queues=None):
    rows=[]
    if performance.get('status')=='unreachable':rows.append('api_unreachable')
    if capture.get('stale',True):rows.append('production_capture_overdue_or_unknown')
    if publication is not None and publication.get('status')!='ready':
        rows.append('fantasy_snapshots_unavailable')
    for queue,seconds in (queues or {}).get('oldest_queued_age_seconds',{}).items():
        threshold={'freshness':45,'presentation':55,'celery':300,'evaluation':1800}.get(queue)
        if threshold is not None and seconds is not None and seconds>threshold:
            rows.append('queue_lag:'+queue)
    if previous and previous.get('process_id') and performance.get('process_id') and previous['process_id']!=performance['process_id']:
        rows.append('api_process_changed_restart_or_deployment')
    for route,stats in performance.get('routes',{}).items():
        # Low-traffic routes can retain a four-day-old failed/slow request.
        # Keep that historical metric visible, but do not call it a current
        # incident when no request has been observed in the last 15 minutes.
        if stats.get('newest_sample_age_seconds', 0) > 900:
            continue
        if stats.get('p95_ms',0)>2000:rows.append('slow_route:'+route)
        if stats.get('server_errors',0):rows.append('server_errors:'+route)
    return rows


async def collect(db):
    settings=get_settings()
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response=await client.get('http://api:8000/operations/performance',
                headers={'Authorization':'Bearer '+settings.fantasy_api_token})
            response.raise_for_status()
            performance=response.json()
    except (httpx.HTTPError,ValueError):
        performance={'status':'unreachable'}
    capture=await capture_status(db)
    from src.services.publication_admission import readiness
    publication=await readiness(db)
    from src.services.runtime_history import queue_probe
    queues=await queue_probe()
    await db.execute(text('SELECT pg_advisory_xact_lock(79431802)'))
    old=await db.get(DerivedCheckpoint,NAME)
    prior=old.payload if old and digest(old.payload)==old.digest else {}
    warnings=alerts(performance,capture,prior.get('latest',{}).get('performance'),publication,queues)
    stamp=datetime.now(timezone.utc).isoformat()
    latest={'at':stamp,'performance':performance,'capture':capture,'fantasy_readiness':publication,
        'queues':{k:v for k,v in queues.items() if k!='publication'},'alerts':warnings}
    history=prior.get('history',[])[-287:]+[{'at':stamp,'process_id':performance.get('process_id'),
        'api_status':performance.get('status','reachable'),'peak_rss_bytes':performance.get('peak_rss_bytes'),
        'valid_snapshot_ratio':publication.get('valid_ratio'),'valid_leagues':publication.get('valid_leagues'),
        'alerts':warnings}]
    payload={'latest':latest,'history':history}
    values={'name':NAME,'digest':digest(payload),'payload':payload,'updated_at':datetime.now(timezone.utc)}
    await db.execute(insert(DerivedCheckpoint).values(**values).on_conflict_do_update(
        index_elements=['name'],set_={k:v for k,v in values.items() if k!='name'}))
    await db.commit()
    return {'at':stamp,'alerts':warnings,'observations':len(history)}


async def status(db):
    row=await db.get(DerivedCheckpoint,NAME)
    if row is None or digest(row.payload)!=row.digest:
        return {'status':'awaiting_monitor','alerts':['monitor_history_unavailable'],'history':[]}
    p=row.payload
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(p['latest']['at'])).total_seconds()
    stale=not 0<=age<=660
    return {**p,'status':'stale' if stale else 'current','age_seconds':round(age),
        'alerts':p['latest']['alerts']+(['monitor_heartbeat_overdue'] if stale else []),
        'scope':'Latest 288 five-minute observations; API latency is its rolling last 200 requests per route, not a fixed time window. Process changes include planned deployments. Alerts are in-app, not external notifications.'}
