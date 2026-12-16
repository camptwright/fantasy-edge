from src.services.operations_history import alerts,status


def test_alerts_distinguish_process_changes_from_proven_oom():
    warnings=alerts({'process_id':'new','routes':{'/slow':{'p95_ms':2500,'server_errors':1}}},
                    {'stale':True},{'process_id':'old'})
    assert 'api_process_changed_restart_or_deployment' in warnings
    assert 'slow_route:/slow' in warnings and 'server_errors:/slow' in warnings
    assert 'production_capture_overdue_or_unknown' in warnings
    assert not any('oom' in w for w in warnings)


def test_alerts_measure_unusable_forecasts_and_freshness_queue_age():
    warnings=alerts({}, {'stale':False},publication={'status':'unavailable'},
        queues={'oldest_queued_age_seconds':{'freshness':50,'celery':None,'evaluation':20}})
    assert 'fantasy_snapshots_unavailable' in warnings and 'queue_lag:freshness' in warnings
    assert 'queue_lag:celery' not in warnings and 'queue_lag:evaluation' not in warnings


async def test_missing_history_is_not_healthy(db):
    assert (await status(db))['status']=='awaiting_monitor'


def test_old_route_failures_do_not_remain_current_incidents_forever():
    performance = {'routes': {
        '/old': {'p95_ms': 4000, 'server_errors': 1, 'newest_sample_age_seconds': 86400},
        '/current': {'p95_ms': 4000, 'server_errors': 1, 'newest_sample_age_seconds': 20}}}
    warnings = alerts(performance, {'stale': False})
    assert 'slow_route:/old' not in warnings and 'server_errors:/old' not in warnings
    assert 'slow_route:/current' in warnings and 'server_errors:/current' in warnings
