import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import datetime,timezone,timedelta

import pytest
from celery import Task
from src.services import publication_admission as pub


class Redis:
    def __init__(self):self.values={};self.hashes={};self.events=[];self.closes=0
    def __enter__(self):return self
    def __exit__(self,*args):self.closes+=1
    def set(self,key,value,**kwargs):
        if kwargs.get('nx') and key in self.values:return False
        self.values[key]=value;return True
    def hset(self,key,mapping):self.hashes.setdefault(key,{}).update(mapping)
    def hincrby(self,key,field,n):self.hashes.setdefault(key,{})[field]=self.hashes.get(key,{}).get(field,0)+n
    def eval(self,script,_n,key,token,*args):
        if self.values.get(key)!=token:return 0
        if script==pub.RELEASE:del self.values[key]
        return 1
    def lpush(self,key,value):self.events.insert(0,json.loads(value))
    def ltrim(self,*args):pass


def test_replaceable_enqueue_coalesces_and_task_owns_lease(monkeypatch):
    redis=Redis();monkeypatch.setattr(pub,'client',lambda:redis)
    sent=[]
    def enqueue(self,args,kwargs,**options):
        sent.append(options);return SimpleNamespace(id='sent')
    monkeypatch.setattr(Task,'apply_async',enqueue)
    task=pub.PublicationTask();task.name='fantasy.refresh_fantasy_models'
    monkeypatch.setattr(task,'AsyncResult',lambda key:SimpleNamespace(id=key))
    assert task.apply_async().id=='sent'
    assert task.apply_async().id.startswith('coalesced-')
    assert len(sent)==1 and sent[0]['expires']==55
    worker=SimpleNamespace(name=task.name,request=SimpleNamespace(headers=sent[0]['headers']))
    with pub.execution(worker) as admitted:assert admitted
    assert redis.events[0]['outcome']=='completed'
    assert redis.events[0]['wait_seconds']>=0
    assert not redis.values
    assert task.apply_async().id=='sent'


def test_obsolete_job_cannot_run_or_release_newer_lease(monkeypatch):
    redis=Redis();monkeypatch.setattr(pub,'client',lambda:redis)
    task=SimpleNamespace(name=pub.JOBS[0],request=SimpleNamespace(headers={'publication_token':'old'}))
    lease,_=pub.keys(task.name,'all');redis.values[lease]='new'
    with pub.execution(task) as admitted:assert not admitted
    assert redis.values[lease]=='new'


def test_failure_is_observed_and_separate_clients_close(monkeypatch):
    clients=[]
    def factory():
        redis=Redis();clients.append(redis);return redis
    monkeypatch.setattr(pub,'client',factory)
    task=SimpleNamespace(name=pub.JOBS[0],request=SimpleNamespace(headers={}))
    for _ in range(2):
        with pytest.raises(ValueError):
            with pub.execution(task):raise ValueError('private provider body')
    assert all(r.closes==1 and r.events[0]['outcome']=='failed' for r in clients)
    assert 'private' not in str([r.events for r in clients])


@pytest.mark.asyncio
async def test_readiness_measures_data_validity_not_http_success(monkeypatch):
    from src.services import workspace_checkpoints
    monkeypatch.setattr(workspace_checkpoints,'read',AsyncMock(side_effect=[{'recipe_version':'v'},None]))
    db=SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:['a','b'])),
        get=AsyncMock(return_value=SimpleNamespace(payload={'generated_at':'2026-10-28T00:00:00+00:00'})))
    report=await pub.readiness(db)
    assert report['status']=='unavailable' and report['valid_ratio']==0.5
    assert report['valid_leagues']==1 and report['configured_leagues']==2


def test_startup_evaluation_only_runs_on_evaluation_consumer(monkeypatch):
    from src.scheduler.celery_app import catch_up_evaluation
    redis=Redis();monkeypatch.setattr(pub,'client',lambda:redis)
    from unittest.mock import Mock
    app=SimpleNamespace(send_task=Mock())
    for queue in ('celery','freshness','presentation','evaluation','evaluation'):
        catch_up_evaluation(SimpleNamespace(app=app,task_consumer=SimpleNamespace(queues=[SimpleNamespace(name=queue)])))
    app.send_task.assert_called_once_with('fantasy.evaluate_models')


def test_only_replaceable_tasks_have_deadline_and_isolated_routes():
    from src.scheduler.celery_app import celery_app
    assert celery_app.conf.task_routes[pub.JOBS[0]]['queue']=='freshness'
    assert celery_app.conf.task_routes[pub.JOBS[1]]['queue']=='presentation'
    assert celery_app.conf.beat_schedule['refresh-fantasy-models']['options']['expires']==55
    assert 'options' not in celery_app.conf.beat_schedule['capture-live-forecasts']


def test_queue_age_uses_envelope_timestamp_and_redacts_body():
    from src.scheduler.celery_app import timestamp_enqueue
    from src.services.runtime_history import queued_age
    headers={};timestamp_enqueue(headers=headers)
    now=datetime.now(timezone.utc)
    assert queued_age(json.dumps({'headers':headers,'body':'private'}),now)>=0
    assert queued_age(json.dumps({'headers':{},'body':'private'}),now) is None
    assert queued_age('invalid private value',now) is None
    assert queued_age(json.dumps({'headers':{'fantasy_enqueued_at':(now+timedelta(seconds=1)).isoformat()}}),now) is None


def test_publication_second_run_uses_fresh_sessions_and_event_loop(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager,contextmanager
    from src.scheduler import audit_work
    from src.services import fantasy_read_model,workspace_checkpoints
    opened=[]
    @asynccontextmanager
    async def database():
        db=SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:['league'])))
        opened.append((db,asyncio.get_running_loop()))
        yield db
    @contextmanager
    def admitted(*args):yield True
    monkeypatch.setattr(audit_work,'get_worker_db',database)
    monkeypatch.setattr(audit_work,'execution',admitted)
    monkeypatch.setattr(fantasy_read_model,'refresh',AsyncMock(return_value={'status':'refreshed'}))
    monkeypatch.setattr(workspace_checkpoints,'read',AsyncMock(return_value=None))
    from unittest.mock import Mock
    dispatch=Mock()
    monkeypatch.setattr(audit_work.refresh_workspace_views,'apply_async',dispatch)
    assert audit_work.refresh_fantasy_models()==[{'status':'refreshed'}]
    assert audit_work.refresh_fantasy_models()==[{'status':'refreshed'}]
    assert len(opened)==6 and len({id(db) for db,_ in opened})==6
    assert opened[0][1] is not opened[3][1]
    assert dispatch.call_count==2
