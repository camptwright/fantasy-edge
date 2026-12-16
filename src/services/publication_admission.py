"""Coalesce replaceable serving jobs without discarding forecast evidence.

Each call owns a short-lived synchronous Redis connection. No clients survive
an asyncio.run boundary. Task/result payloads never enter operational metrics.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from time import monotonic
from uuid import uuid4

from celery import Task
from redis import Redis
from config.settings import get_settings

PENDING_SECONDS=65
ACTIVE_SECONDS=150
JOBS=('fantasy.refresh_fantasy_models','fantasy.refresh_workspace_views')
RENEW="if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('expire',KEYS[1],ARGV[2]) else return 0 end"
RELEASE="if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end"


def client():
    return Redis.from_url(get_settings().redis_url,decode_responses=True,socket_connect_timeout=2,socket_timeout=2)


def keys(name,scope):
    return 'publication:lease:'+name+':'+scope,'publication:metrics:'+name+':'+scope


def observe(redis, method, *args, **kwargs):
    """Telemetry failure must not block publication or lease release."""
    try:return getattr(redis,method)(*args,**kwargs)
    except Exception:return None


class PublicationTask(Task):
    """One queued/running replacement per scope, safe across beat processes."""
    abstract=True
    def apply_async(self,args=None,kwargs=None,**options):
        args=args or ();kwargs=kwargs or {}
        scope=str(args[0] if args else kwargs.get('league_id','all'))
        lease,metrics=keys(self.name,scope)
        token=uuid4().hex
        with client() as redis:
            if not redis.set(lease,token,nx=True,ex=PENDING_SECONDS):
                observe(redis,'hincrby',metrics,'coalesced',1)
                return self.AsyncResult('coalesced-'+token)
            queued_at=datetime.now(timezone.utc).isoformat()
            observe(redis,'hset',metrics,mapping={'last_enqueued_at':queued_at,'task':self.name,'scope':scope,'state':'queued'})
            options['headers']={**(options.get('headers') or {}),'publication_token':token,'publication_scope':scope,'enqueued_at':queued_at}
            options['expires']=55
            try:return super().apply_async(args=args,kwargs=kwargs,**options)
            except BaseException:
                redis.eval(RELEASE,1,lease,token)
                raise


@contextmanager
def execution(task,scope='all'):
    """Adopt only the currently admitted job and release only our own token."""
    headers=task.request.headers or {}
    scope=str(scope)
    lease,metrics=keys(task.name,scope)
    token=headers.get('publication_token') or uuid4().hex
    started=datetime.now(timezone.utc)
    with client() as redis:
        if not headers.get('publication_token'):
            if not redis.set(lease,token,nx=True,ex=PENDING_SECONDS):
                yield False
                return
        if not redis.eval(RENEW,1,lease,token,ACTIVE_SECONDS):
            observe(redis,'hincrby',metrics,'obsolete',1)
            yield False
            return
        wait=None
        try:wait=max(0,(started-datetime.fromisoformat(headers['enqueued_at'])).total_seconds())
        except (KeyError,ValueError,TypeError):pass
        observe(redis,'hset',metrics,mapping={'state':'running','last_started_at':started.isoformat(),
            **({'last_wait_seconds':round(wait,3)} if wait is not None else {})})
        tick=monotonic();outcome='failed'
        try:
            yield True
            outcome='completed'
        finally:
            event={'task':task.name,'scope':scope,'started_at':started.isoformat(),
                'completed_at':datetime.now(timezone.utc).isoformat(),'wait_seconds':wait,
                'runtime_seconds':round(monotonic()-tick,3),'outcome':outcome}
            observe(redis,'hset',metrics,mapping={'state':outcome,'last_completed_at':event['completed_at'],
                'last_runtime_seconds':event['runtime_seconds']})
            observe(redis,'hincrby',metrics,outcome,1)
            observe(redis,'lpush','publication:history',json.dumps(event))
            observe(redis,'ltrim','publication:history',0,287)
            redis.eval(RELEASE,1,lease,token)


async def metrics_snapshot(redis):
    """Bounded aggregate without inspecting broker task bodies or secrets."""
    history=await redis.lrange('publication:history',0,287)
    events=[]
    for raw in history:
        try:events.append(json.loads(raw))
        except (ValueError,TypeError):continue
    jobs=[]
    async for key in redis.scan_iter(match='publication:metrics:*',count=32):
        row=await redis.hgetall(key)
        if row:
            row={(k.decode() if isinstance(k,bytes) else k):(v.decode() if isinstance(v,bytes) else v) for k,v in row.items()}
            lease,_=keys(row.get('task',''),row.get('scope','all'))
            row['lease_ttl_seconds']=await redis.ttl(lease)
            if row.get('state')=='running' and row['lease_ttl_seconds']<=0:
                row['state']='lease_lost_outcome_unknown'
            if row.get('state')=='queued':
                if row['lease_ttl_seconds']<=0:row['state']='expired_or_lost'
                else:
                    try:row['queued_age_seconds']=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(row['last_enqueued_at'])).total_seconds())
                    except (KeyError,ValueError,TypeError):pass
            jobs.append(row)
        if len(jobs)>=64:break
    waits=[e['wait_seconds'] for e in events if isinstance(e.get('wait_seconds'),(int,float))]
    return {'events':events,'jobs':jobs,'max_recent_wait_seconds':max(waits,default=None),
        'oldest_queued_age_seconds':max((r['queued_age_seconds'] for r in jobs if 'queued_age_seconds' in r),default=None),
        'scope':'Most recent 288 publication executions; separate queue counts omit reserved/running jobs.'}


async def readiness(db):
    from sqlalchemy import select
    from src.models.sleeper import SleeperLeague
    from src.models.governance import DerivedCheckpoint
    from src.services.workspace_checkpoints import read
    ids=list((await db.scalars(select(SleeperLeague.league_id).where(SleeperLeague.sport=='nfl'))).all())
    rows=[]
    for league_id in ids:
        current=await read(db,league_id)
        stored=await db.get(DerivedCheckpoint,'fantasy:'+league_id)
        payload=stored.payload if stored and isinstance(stored.payload,dict) else {}
        rows.append({'league_id':league_id,'valid':current is not None,
            'last_generated_at':payload.get('generated_at'),'expires_at':payload.get('expires_at'),
            'recipe_version':current.get('recipe_version') if current else None})
    valid=sum(r['valid'] for r in rows)
    return {'status':'ready' if rows and valid==len(rows) else 'unavailable',
        'valid_leagues':valid,'configured_leagues':len(rows),'valid_ratio':valid/len(rows) if rows else None,
        'leagues':rows,'sampled_at':datetime.now(timezone.utc).isoformat(),
        'scope':'Current usable checkpoints; valid ratio is per observation, not an uptime percentage.'}
