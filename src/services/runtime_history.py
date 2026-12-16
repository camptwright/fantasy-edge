"""Bounded cross-service observations, separate from prediction evidence.

Only writes one derived checkpoint. No Docker socket, provider access, Celery
dispatch, query text, task payloads or credentials in observations.
"""
import asyncio
import json
from datetime import datetime, timezone
from time import monotonic

import httpx
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from config.settings import get_settings
from src.models.governance import DerivedCheckpoint
from src.services.forecast_evidence import digest

NAME = 'workspace-runtime-history'
RETENTION = 288
SERVICES = {'production_api': 'http://api:8000', 'preview_api': 'http://workspace-api:8000'}


def queued_age(message,now):
    """Only archive age; task bodies, arguments and queue contents stay private."""
    try:
        if not isinstance(message,(str,bytes)) or len(message)>65536:return None
        headers=json.loads(message).get('headers',{})
        stamp=headers.get('fantasy_enqueued_at') or headers.get('enqueued_at')
        age=(now-datetime.fromisoformat(stamp)).total_seconds()
        return round(age,3) if age>=0 else None
    except (TypeError,ValueError,AttributeError):return None


async def api_probe(client, base):
    started = monotonic()
    try:
        response = await client.get(base + '/operations/performance')
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get('routes'), dict) or not data.get('process_id'):
            raise ValueError('Invalid metrics')
        # Whitelist fields; never archive arbitrary upstream error bodies.
        result = {key: data.get(key) for key in (
            'process_id', 'started_at', 'current_rss_bytes', 'peak_rss_bytes')}
        routes = list(data['routes'].values())[:129]
        result.update(status='reachable', route_count=len(routes),
                      rolling_5xx=sum(r.get('server_errors', 0) for r in routes),
                      rolling_max_p95_ms=max((r.get('p95_ms', 0) for r in routes), default=None))
        if base == SERVICES['preview_api']:
            ready = await client.get(base + '/health/ready')
            ready.raise_for_status()
            if ready.json().get('status') != 'ready':
                raise ValueError('Invalid readiness')
        return {**result, 'probe_ms': round((monotonic()-started)*1000, 2)}
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return {'status': 'unreachable_or_not_ready', 'probe_ms': round((monotonic()-started)*1000, 2)}


async def queue_probe():
    try:
        async with Redis.from_url(get_settings().redis_url, socket_connect_timeout=2,
                                  socket_timeout=2) as redis:
            # Kombu Redis transport's default priority buckets. Never consume jobs.
            queues=('celery','evaluation','freshness','presentation')
            keys = [queue + (f'\x06\x16{p}' if p else '')
                    for queue in queues for p in (0, 3, 6, 9)]
            async with redis.pipeline(transaction=False) as pipe:
                for key in keys:
                    pipe.llen(key)
                lengths = await pipe.execute()
            async with redis.pipeline(transaction=False) as pipe:
                for key in keys:pipe.lindex(key,-1)
                oldest=await pipe.execute()
            ages=[queued_age(row,datetime.now(timezone.utc)) for row in oldest]
            from src.services.publication_admission import metrics_snapshot
            return {'status': 'reachable', 'waiting': {
                q:sum(lengths[i*4:(i+1)*4]) for i,q in enumerate(queues)},
                'oldest_queued_age_seconds':{q:max((v for v in ages[i*4:(i+1)*4] if v is not None),default=None)
                    for i,q in enumerate(queues)},
                'queue_age_scope':'Oldest visible task per priority bucket; legacy unstamped and reserved/running jobs have unknown age.',
                'publication':await metrics_snapshot(redis)}
    except Exception:
        # Driver errors may include credentials; persist only the state.
        return {'status': 'unreachable', 'waiting': None}


async def database_probe(factory):
    started = monotonic()
    try:
        async with factory() as db:
            row = (await db.execute(text('''
                SELECT count(*) AS connections,
                       count(*) FILTER (WHERE state='active') AS active,
                       count(*) FILTER (WHERE wait_event_type='Lock') AS lock_waiters,
                       count(*) FILTER (WHERE state='idle in transaction') AS idle_in_transaction
                FROM pg_stat_activity
                WHERE datname=current_database() AND pid<>pg_backend_pid()
            '''))).mappings().one()
            return {'status': 'reachable', **dict(row), 'probe_ms': round((monotonic()-started)*1000, 2)}
    except Exception:
        return {'status': 'unreachable', 'probe_ms': round((monotonic()-started)*1000, 2)}


def compact_observation(observation, *, latest=False):
    """Retain publication detail once; also heal legacy oversized checkpoints.

    Aggregate values describe the full sampled ring, not just displayed events.
    """
    if not isinstance(observation, dict):
        return {}
    result = {k: observation[k] for k in ('at', 'production_api', 'preview_api',
              'database', 'fantasy_readiness') if k in observation}
    queues = observation.get('queues')
    if isinstance(queues, dict):
        queues = {k: queues[k] for k in ('status', 'waiting',
                  'oldest_queued_age_seconds', 'queue_age_scope') if k in queues}
        publication = observation['queues'].get('publication')
        if isinstance(publication, dict):
            summary = {k: publication[k] for k in ('max_recent_wait_seconds',
                       'oldest_queued_age_seconds', 'scope') if k in publication}
            if latest:
                for key, limit in (('events', 8), ('jobs', 64)):
                    value = publication.get(key)
                    summary[key] = value[:limit] if isinstance(value, list) else []
            queues['publication'] = summary
        result['queues'] = queues
    return result


def append_observation(prior, observation):
    history = prior.get('history', []) if isinstance(prior, dict) else []
    if not isinstance(history, list):
        history = []
    return {'latest': compact_observation(observation, latest=True),
            'history': [compact_observation(row) for row in
                        history[-(RETENTION-1):] + [observation]]}


async def persist(db, observation):
    # Nonblocking lock: a second observer must not wait behind an unhealthy writer.
    if not await db.scalar(text('SELECT pg_try_advisory_xact_lock(79431803)')):
        return False
    old = await db.get(DerivedCheckpoint, NAME)
    prior = old.payload if old and digest(old.payload) == old.digest else {}
    payload = append_observation(prior, observation)
    values = {'name': NAME, 'payload': payload, 'digest': digest(payload),
              'updated_at': datetime.now(timezone.utc)}
    await db.execute(insert(DerivedCheckpoint).values(**values).on_conflict_do_update(
        index_elements=['name'], set_={k: v for k, v in values.items() if k != 'name'}))
    await db.commit()
    return True


async def collect():
    # Fresh engine and Redis client on every observation, safe across asyncio.run.
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool,
        connect_args={'timeout': 3, 'server_settings': {'statement_timeout': '2000',
                                                     'lock_timeout': '1000'}})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with asyncio.timeout(20):
            async with httpx.AsyncClient(timeout=3, headers={
                    'Authorization': 'Bearer ' + get_settings().fantasy_api_token}) as client:
                production, preview, queues, database = await asyncio.gather(
                    *(api_probe(client, url) for url in SERVICES.values()),
                    queue_probe(), database_probe(factory))
            observation = {'at': datetime.now(timezone.utc).isoformat(),
                           'production_api': production, 'preview_api': preview,
                           'queues': queues, 'database': database}
            async with factory() as db:
                from src.services.publication_admission import readiness
                observation['fantasy_readiness']=await readiness(db)
                saved = await persist(db, observation)
            return {'status': 'saved' if saved else 'observer_already_writing', 'at': observation['at']}
    finally:
        await engine.dispose()


async def status(db):
    row = await db.get(DerivedCheckpoint, NAME)
    if row is None or digest(row.payload) != row.digest:
        return {'status': 'awaiting_observer', 'history': []}
    try:
        age = (datetime.now(timezone.utc)-datetime.fromisoformat(row.payload['latest']['at'])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return {'status': 'invalid_observation', 'history': []}
    return {**row.payload, 'status': 'current' if 0 <= age <= 660 else 'stale',
            'age_seconds': round(age), 'scope':
            'Up to 288 five-minute snapshots, not continuous tracing. Queue counts exclude running/reserved jobs; '
            'zero waiting does not prove worker health. API 5xx/p95 values are rolling request windows, not interval totals. '
            'Database counts are point-in-time, not CPU or query-duration measurements. '
            'Observer freshness is not a declaration that every service is healthy.'}
