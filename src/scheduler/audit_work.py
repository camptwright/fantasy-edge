"""Isolated worker loops for audit evidence; no serving promotion."""
import asyncio
from datetime import datetime,timezone
from src.db.client import get_worker_db
from src.scheduler.celery_app import celery_app
from src.services.publication_admission import PublicationTask,execution


@celery_app.task(name='fantasy.observe_operations',soft_time_limit=20,time_limit=30)
def observe_operations():
    async def run():
        from src.services.operations_history import collect
        async with get_worker_db() as db:return await collect(db)
    return asyncio.run(run())


@celery_app.task(name='fantasy.refresh_fantasy_models',base=PublicationTask,bind=True,soft_time_limit=90,time_limit=120)
def refresh_fantasy_models(self):
    async def run():
        from sqlalchemy import select
        from src.models.sleeper import SleeperLeague
        from src.services.fantasy_read_model import refresh
        async with get_worker_db() as db:
            ids=list((await db.scalars(select(SleeperLeague.league_id).where(SleeperLeague.sport=='nfl'))).all())
        results=[]
        for league_id in ids:
            from sqlalchemy.exc import DBAPIError
            # A concurrent refresh/source transaction may invalidate a
            # repeatable-read snapshot. Retry with a fresh session, never with
            # the aborted transaction or a cross-loop engine.
            for attempt in range(3):
                try:
                    async with get_worker_db() as db:
                        result=await refresh(db,league_id)
                        if result.get('status')=='refreshed':
                            try:refresh_workspace_views.apply_async(args=[league_id])
                            except Exception:
                                import logging
                                logging.getLogger(__name__).warning('Workspace summaries deferred for league %s',league_id)
                            # A presentation journal failure cannot roll back a
                            # committed current serving checkpoint.
                            try:
                                from src.services.personal_change_brief import observe
                                from src.services.workspace_checkpoints import read
                                async with get_worker_db() as journal_db:
                                    current=await read(journal_db,league_id)
                                    if current:await observe(journal_db,current)
                            except Exception:
                                import logging
                                logging.getLogger(__name__).warning('Personal brief publication deferred for league %s',league_id)
                    results.append(result)
                    break
                except DBAPIError as exc:
                    if getattr(exc.orig,'sqlstate',None)!='40001' or attempt==2:raise
        return results
    with execution(self) as admitted:
        return asyncio.run(run()) if admitted else {'status':'coalesced_or_obsolete'}


@celery_app.task(name='fantasy.refresh_workspace_views',base=PublicationTask,bind=True,soft_time_limit=90,time_limit=120)
def refresh_workspace_views(self,league_id):
    async def run():
        from src.services.workspace_background import refresh
        async with get_worker_db() as db:return await refresh(db,league_id)
    with execution(self,league_id) as admitted:
        return asyncio.run(run()) if admitted else {'status':'coalesced_or_obsolete'}


@celery_app.task(name='fantasy.research_shadow',soft_time_limit=240,time_limit=300)
def research_shadow():
    async def run():
        from src.services.research_shadow_ledger import capture,close
        async with get_worker_db() as db:
            return {'capture':await capture(db),'closes':await close(db)}
    return asyncio.run(run())


@celery_app.task(name='fantasy.retention_research',soft_time_limit=240,time_limit=300)
def retention_research():
    from src.services.retention_pipeline import execute
    return [{k:v for k,v in report.items() if k!='grades'} for report in asyncio.run(execute())]


@celery_app.task(name='fantasy.specialist_research',soft_time_limit=240,time_limit=300)
def specialist_research():
    from src.services.fantasy_specialist_prospective import execute
    return [{k:v for k,v in report.items() if k!='grades'} for report in asyncio.run(execute())]


@celery_app.task(name='fantasy.register_nfl_lab',soft_time_limit=240,time_limit=300)
def register_nfl_lab():
    async def run():
        from src.services.nfl_lab_registry import execute
        async with get_worker_db() as db:return await execute(db)
    return asyncio.run(run())


@celery_app.task(name='fantasy.refresh_nfl_stats',soft_time_limit=1500,time_limit=1800)
def refresh_nfl_stats():
    async def run():
        from src.ingest.players import ingest_players
        from src.services.nfl_epa_feed import refresh
        now=datetime.now(timezone.utc);season=now.year if now.month>=3 else now.year-1
        async with get_worker_db() as db:
            await ingest_players(db)  # first: stats of players missing from our list are dropped
            return await refresh(db,season)
    return asyncio.run(run())


@celery_app.task(name='fantasy.refresh_snap_counts',soft_time_limit=600,time_limit=720)
def refresh_snap_counts():
    async def run():
        from src.ingest.usage import refresh_snap_counts as refresh
        now=datetime.now(timezone.utc);season=now.year if now.month>=3 else now.year-1
        async with get_worker_db() as db:return await refresh(db,season)
    return asyncio.run(run())


@celery_app.task(name='fantasy.projection_engine_research',soft_time_limit=840,time_limit=900)
def projection_engine_research():
    """Freeze pregame engine projections, then grade them against Sleeper's.

    Steps are independent: on 2026-10-14 one step's exception (the engine report)
    silently stopped every later step (ESPN freezes, win-probability capture) for
    a day. Each step now records its own error and the task fails at the end."""
    async def run():
        from src.services import (availability_rates, espn_projections, outcome_prospective, schedule_strength,
                                  sleeper_pool, sleeper_trending)
        from src.services.projection_engine_prospective import capture, report
        from src.services.projection_engine_serving import refresh
        out,errors={},{}
        async with get_worker_db() as db:
            steps=(('capture',capture),('graded',report),('depth',lambda db:report(db,'depth')),('research',refresh),
                   ('espn',espn_projections.capture),('pool_capture',sleeper_pool.capture),('pool',sleeper_pool.report),
                   ('trending',sleeper_trending.refresh),('injury_reports',availability_rates.refresh),('schedule_strength',schedule_strength.refresh),
                   ('win',outcome_prospective.capture),('win_report',outcome_prospective.report))
            for name,step in steps:
                try:
                    out[name]=await step(db)
                except Exception as exc:  # noqa: BLE001 - recorded, re-raised below
                    await db.rollback()
                    errors[name]=f'{type(exc).__name__}: {exc}'[:300]
        graded,depth,pool=out.get('graded') or {},out.get('depth') or {},out.get('pool') or {}
        result={'capture':out.get('capture'),'espn':out.get('espn'),'trending':out.get('trending'),
                'schedule_strength':out.get('schedule_strength'),
                'win_probability':{'captured':out.get('win'),'statuses':(out.get('win_report') or {}).get('statuses')},
                'statuses':graded.get('statuses'),'promotion_blockers':(graded.get('promotion') or {}).get('blockers'),
                'depth_statuses':depth.get('statuses'),'research':out.get('research'),
                'pool':{'capture':out.get('pool_capture'),'statuses':pool.get('statuses')},
                'errors':errors,'serving_promoted':False}
        if errors:
            raise RuntimeError(f'projection_engine_research steps failed: {errors}')
        return result
    return asyncio.run(run())


@celery_app.task(name='fantasy.projection_engine_v2',soft_time_limit=840,time_limit=900)
def projection_engine_v2():
    """Serve engine v2 for the nearest week, freeze its pregame forecasts, then grade them against frozen Sleeper.

    Decisions blend the served values 50/50 with Sleeper (owner decision
    2026-10-15). A separate task so its nflverse downloads can never delay
    v1's capture."""
    async def run():
        from src.services import projection_engine_v2_serving, sleeper_season_projections
        from src.services.projection_engine_prospective import report
        out,errors={},{}
        async with get_worker_db() as db:
            for name,step in (('serve',projection_engine_v2_serving.run),('graded',lambda db:report(db,'v2')),
                              ('season_projections',sleeper_season_projections.capture)):
                try:
                    out[name]=await step(db)
                except Exception as exc:  # noqa: BLE001 - recorded, re-raised below
                    await db.rollback()
                    errors[name]=f'{type(exc).__name__}: {exc}'[:300]
        served=out.get('serve') or {}
        graded=out.get('graded') or {}
        result={'serving':served.get('serving'),'capture':served.get('capture'),'statuses':graded.get('statuses'),
                'blend':((graded.get('production_blend') or {}).get('all_paired') or {}).get('paired_difference'),
                'espn_statuses':(graded.get('espn_league') or {}).get('statuses'),
                'season_projections':out.get('season_projections'),'errors':errors}
        if errors:
            raise RuntimeError(f'projection_engine_v2 steps failed: {errors}')
        return result
    return asyncio.run(run())


@celery_app.task(name='fantasy.compress_raw_archive',soft_time_limit=1500,time_limit=1800)
def compress_raw_archive():
    """Lossless gzip of day-old append-only archive files; see raw_retention.COMPRESSIBLE."""
    from src.services.raw_retention import compress_daily
    return compress_daily()


@celery_app.task(name='fantasy.raw_retention_report',soft_time_limit=240,time_limit=300)
def raw_retention_report():
    async def run():
        from src.services.raw_retention import retain
        from src.scheduler.calibration import archive
        async with get_worker_db() as db:
            report=await retain(db)
        return {'manifest':archive('retention-manifests',report),'deleted':0,
            'candidate_bytes':report['candidate_bytes'],'status':report['status'],
            'compressed':report['compressed'],'bytes_saved':report['bytes_saved']}
    return asyncio.run(run())


@celery_app.task(name='fantasy.capture_served_decisions',soft_time_limit=90,time_limit=120)
def capture_served_decisions():
    from src.services.served_blend_prospective import execute
    return asyncio.run(execute(capture_only=True))


@celery_app.task(name='fantasy.grade_served_decisions',soft_time_limit=540,time_limit=600)
def grade_served_decisions():
    from src.services.served_blend_prospective import execute
    report = asyncio.run(execute(grade_only=True))
    return {k: report[k] for k in ('status', 'statuses', 'cohorts', 'generated_at')}


@celery_app.task(name='fantasy.nba_prop_evidence',soft_time_limit=540,time_limit=600)
def nba_prop_evidence():
    from src.services.nba_prop_evidence import execute
    report = asyncio.run(execute())
    return {k: report[k] for k in ('status', 'statuses', 'calibration', 'generated_at')}


@celery_app.task(name='fantasy.archive_nba_official_availability',soft_time_limit=90,time_limit=120)
def archive_nba_official_availability():
    async def run():
        from src.services.nba_availability import collect
        async with get_worker_db() as db:
            return await collect(db)
    return asyncio.run(run())
