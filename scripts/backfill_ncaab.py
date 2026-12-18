"""One-off men's college basketball history backfill (research sport "ncaab").

Phases, each resumable and safe to re-run:

1. scores - every Division I scoreboard day (Nov 1 .. Apr 10) for each
   season, through the same `_upsert_event` the live ESPN sync uses (team
   identity, neutral site, tournament note, poll rank / tournament seed,
   Elo). Scoreboard odds are deliberately NOT recorded: on a past game they
   would be stored as a "live" line observed today. Closing lines come from
   the box phase instead.
2. elo - one chronological replay over every final, because games the
   live sync finalised before the backfill ran were applied out of order.
3. box - team box scores + pickcenter closing lines (src/ingest/ncaab_box.py),
   newest season first, at a gentle request rate, until nothing is due.

Run detached on the server, e.g.:
    docker compose run -d --name ncaab-backfill --no-deps evaluation \
        python scripts/backfill_ncaab.py --seasons 2010-2027
Season = ESPN's season year, i.e. the year of that season's tournament.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select

import src.models.identity  # noqa: F401  (register every table)
import src.models.ratings  # noqa: F401
from config.settings import get_settings
from src.db.client import get_worker_db
from src.ingest import ncaab_box
from src.ingest.espn import _ESPN_SCOREBOARD_PARAMS, _upsert_event
from src.ingest.runs import record_run
from src.models.facts import Game
from src.services.team_rating_repair import repair_changed_score

SPORT = "ncaab"
PAUSE = 0.35  # seconds between scoreboard requests


def season_days(season: int, today: date) -> list[date]:
    start, end = date(season - 1, 11, 1), min(date(season, 4, 10), today - timedelta(days=1))
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


async def scores(seasons: list[int]) -> None:
    url = f"{get_settings().espn_base_urls[SPORT]}/scoreboard"
    today = datetime.now(timezone.utc).date()
    async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for season in seasons:
            started, games = time.monotonic(), 0
            async with get_worker_db() as db:
                async with record_run(db, "espn_ncaab_backfill") as run:
                    for day in season_days(season, today):
                        for attempt in range(4):
                            response = await client.get(url, params={"dates": f"{day:%Y%m%d}", "limit": "1000",
                                                                     **_ESPN_SCOREBOARD_PARAMS[SPORT]})
                            if response.status_code not in (429, 500, 502, 503, 504):
                                break
                            await asyncio.sleep(5 * (attempt + 1))
                        response.raise_for_status()
                        for event in response.json().get("events") or []:
                            if await _upsert_event(db, event, run, SPORT) is not None:
                                games += 1
                        await db.commit()
                        await asyncio.sleep(PAUSE)
                    run.rows_written = games
                    run.detail = f"season {season}"
                await db.commit()
            print(f"scores {season}: {games} games in {time.monotonic() - started:.0f}s", flush=True)


async def elo() -> None:
    async with get_worker_db() as db:
        latest = await db.scalar(select(Game).where(Game.sport == SPORT, Game.status == "final")
                                 .order_by(Game.game_time.desc().nulls_last()).limit(1))
        if latest is None:
            print("elo: no finals", flush=True)
            return
        await repair_changed_score(db, latest, None, retry=True)
        await db.commit()
    print("elo: replayed", flush=True)


async def box(concurrency: int, batch: int) -> None:
    ncaab_box.CONCURRENCY = concurrency
    total = {"synced": 0, "failed": 0}
    started = time.monotonic()
    while True:
        async with get_worker_db() as db:
            result = await ncaab_box.sync_ncaab_box(db, limit=batch)
        if result.get("busy"):  # the scheduled task is mid-batch
            await asyncio.sleep(30)
            continue
        if not result.get("due"):
            break
        for key in total:
            total[key] += result.get(key, 0)
        print(f"box: +{result['synced']} synced, +{result['failed']} failed "
              f"(total {total['synced']}/{total['failed']}, {time.monotonic() - started:.0f}s)", flush=True)
        if result["synced"] == 0:  # everything left is failing now; retries are backed off
            break
    print(f"box: done {total}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seasons", default="2010-2027", help="first-last ESPN season years, inclusive")
    parser.add_argument("--phases", default="scores,elo,box")
    parser.add_argument("--box-concurrency", type=int, default=2)
    parser.add_argument("--box-batch", type=int, default=200)
    args = parser.parse_args()
    first, _, last = args.seasons.partition("-")
    seasons = list(range(int(first), int(last or first) + 1))
    phases = set(args.phases.split(","))
    if "scores" in phases:
        asyncio.run(scores(seasons))
    if "elo" in phases:
        asyncio.run(elo())
    if "box" in phases:
        asyncio.run(box(args.box_concurrency, args.box_batch))


if __name__ == "__main__":
    main()
