"""Pick a bracket for a pool (research sport ``ncaab``): the entry most likely to
finish first among N other entries, not the one with the most expected points.

Reads the field, regions, Final Four pairing and public pick rates from
ESPN's Tournament Challenge (live from Selection Sunday), the model's ratings
as of ``--as-of`` (default today) from the database, and prints the picks
region by region with P(win) next to the max-expected-points bracket's.
Run it after the First Four - before then ESPN's bracket holds "TBD" slots
and the script says so.

Usage (on the server):
    docker compose exec -T -e PYTHONPATH=/app evaluation python scripts/ncaab_pool.py --pool-size 25
    # dry run on a past tournament, ratings frozen the day before it:
    docker compose exec -T -e PYTHONPATH=/app evaluation python scripts/ncaab_pool.py --season 2026 --as-of 2026-03-17 --pool-size 25
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date, datetime, timezone

import numpy as np
from sqlalchemy import text

import src.models.identity  # noqa: F401  (register every table)
import src.models.ratings  # noqa: F401
from src.db.client import get_worker_db
from src.services import ncaab_bracket as nb, ncaab_pool
from src.services.ncaab_forecasts import current_ratings, local_day, season_of


async def main(season: int | None, as_of: date | None, pool_size: int, sims: int, out: str | None) -> None:
    as_of = as_of or local_day(datetime.now(timezone.utc))
    season = season or season_of(as_of)
    challenge = ncaab_pool.parse_challenge(await ncaab_pool.fetch_challenge(season))
    async with get_worker_db() as db:
        teams = (await db.execute(text("select id::text, name, espn_id from teams where sport = 'ncaab'"))).all()
        ratings = await current_ratings(db, as_of)
    by_espn = {str(eid): tid for tid, _, eid in teams if eid}
    names = {tid: name for tid, name, _ in teams}
    missing = [challenge.names[c] for c in challenge.rates if c not in by_espn]
    if missing:
        raise SystemExit(f"teams not in the database: {missing}")
    bracket = nb.build([(region, {by_espn[c]: seed for c, seed in teams_.items()}) for region, teams_ in challenge.regions])
    public = {by_espn[c]: r for c, r in challenge.rates.items()}
    pool = ncaab_pool.Pool(bracket, ncaab_pool.shrink(ratings.win_prob, bracket.seeds), public, sims=sims, names=names)
    best, chalk, entries = pool.optimise(pool_size)

    print(f"{season} tournament, ratings as of {ratings.as_of}, pool of {pool_size + 1} entries "
          f"(you + {pool_size}); a random entry wins {1 / (pool_size + 1):.1%}")
    print(f"  recommended  ({best.label}): P(win) {best.win_prob:.1%}, expected points {best.expected_points:.0f}")
    print(f"  max points   (champion {pool.labels[chalk.picks[62]]}): P(win) {chalk.win_prob:.1%}, "
          f"expected points {chalk.expected_points:.0f}")
    picks = pool.describe(best.picks)
    for i, region in enumerate(bracket.regions):
        print(f"\n{region}")
        for r in range(1, 5):
            width = 16 >> r
            print(f"  {nb.ROUNDS[r - 1]:>8}: " + ", ".join(picks[nb.ROUNDS[r - 1]][i * width:(i + 1) * width]))
    print(f"\nFinal: {' vs '.join(picks['Final'])}   Champion: {picks['Champion'][0]}")
    rows = [(pool.labels[s], nb.ROUNDS[r - 1], pool.p[s, r], pool.q[s, r - 1])
            for s, r in zip(best.picks.tolist(), ncaab_pool.NODE_ROUND.tolist()) if r >= 3]
    print("\nLater-round picks: model chance vs share of the public making the same pick")
    for team, rnd, p, q in sorted(rows, key=lambda x: (nb.ROUNDS.index(x[1]), -x[2])):
        print(f"  {rnd:>8} {team:<24} model {p:6.1%}   public {q:6.1%}")
    print("\nOther candidates:")
    for e in entries[1:6]:
        print(f"  {e.label:<45} P(win) {e.win_prob:.1%}  expected points {e.expected_points:.0f}")
    if out:
        with open(out, "w") as fh:
            json.dump({"season": season, "as_of": str(ratings.as_of), "pool_size": pool_size,
                       "recommended": {"label": best.label, "win_prob": best.win_prob,
                                       "expected_points": best.expected_points, "picks": picks},
                       "max_points": {"win_prob": chalk.win_prob, "expected_points": chalk.expected_points,
                                      "picks": pool.describe(chalk.picks)},
                       "advancement": {pool.labels[k]: np.round(pool.p[k, 1:], 4).tolist() for k in range(64)},
                       "public": {pool.labels[k]: np.round(pool.q[k], 4).tolist() for k in range(64)}}, fh, indent=1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool-size", type=int, required=True, help="number of OTHER entries in the pool")
    ap.add_argument("--season", type=int)
    ap.add_argument("--as-of", type=date.fromisoformat)
    ap.add_argument("--sims", type=int, default=20000)
    ap.add_argument("--out")
    a = ap.parse_args()
    asyncio.run(main(a.season, a.as_of, a.pool_size, a.sims, a.out))
