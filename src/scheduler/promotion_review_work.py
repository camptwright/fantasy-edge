"""Daily promotion review: every experiment against what it would replace. Never promotes."""
import asyncio

from src.db.client import get_worker_db
from src.scheduler.celery_app import celery_app


@celery_app.task(name='fantasy.promotion_review', queue='evaluation', soft_time_limit=1500, time_limit=1800)
def promotion_review():
    async def run():
        from src.services import promotion_review
        async with get_worker_db() as db:
            return await promotion_review.run(db)
    return asyncio.run(run())
