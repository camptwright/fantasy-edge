"""Hourly anytime-TD scorer lab: freeze pregame forecasts, refresh the board, grade."""
import asyncio

from src.db.client import get_worker_db
from src.scheduler.celery_app import celery_app


@celery_app.task(name='fantasy.td_scorer_lab', queue='evaluation', soft_time_limit=240, time_limit=300)
def td_scorer_lab():
    async def run():
        from src.services import td_scorer_lab
        async with get_worker_db() as db:
            return await td_scorer_lab.run(db)
    return asyncio.run(run())
