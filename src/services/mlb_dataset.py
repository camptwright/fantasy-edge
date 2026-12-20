"""MLB research dataset: one compact record per regular-season game, built from
the official MLB Stats API (no key) for the batter/pitcher engines.

The production results table (``player_game_stats``) feeds prop grading and
lacks what a per-plate-appearance model needs - batting-order slot, the
starting pitcher, batters faced, hit-by-pitch, ballpark and handedness - so
the research data lives here instead, as files, and never touches it.

Layout under ``<raw_archive_dir>/mlb-research/``:
- ``games/<season>/<gamePk>.json``: ``compact()`` of the final boxscore.
- ``pbp/<season>/<gamePk>.json``: ``plays()`` of the play-by-play, one
  [batter, pitcher, batter side, pitcher hand, outcome] per plate appearance
  (outcome = index into mlb_engine.OUTCOMES), for platoon splits.
- ``people.json``: {person id: [bats, throws]} from ``/people`` (L/R/S).

``build`` is restartable: a game already on disk is never fetched again.
Verified live 2026-12-19 against gamePk 778150 (boxscore ``battingOrder``
"100" = slot 1 starter, "101" = a slot-1 substitute; ``pitchers`` in
appearance order, so the first is the starter).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx

from config.settings import get_settings

BAT_FIELDS = ("plateAppearances", "atBats", "hits", "doubles", "triples", "homeRuns", "baseOnBalls",
              "intentionalWalks", "hitByPitch", "strikeOuts", "sacFlies", "sacBunts")
BAT_KEYS = ("pa", "ab", "h", "d", "t", "hr", "bb", "ibb", "hbp", "so", "sf", "sh")
PITCH_FIELDS = ("battersFaced", "outs", "strikeOuts", "baseOnBalls", "hitByPitch", "hits", "homeRuns",
                "earnedRuns", "numberOfPitches")
PITCH_KEYS = ("bf", "outs", "so", "bb", "hbp", "h", "hr", "er", "pitches")
CONCURRENCY = 6
OUTCOME_OF = {"strikeout": 0, "strike_out": 0, "strikeout_double_play": 0, "strikeout_triple_play": 0,
              "walk": 1, "intent_walk": 1, "hit_by_pitch": 1, "single": 2, "double": 3, "triple": 4, "home_run": 5,
              # every other event type MLB flags as a plate appearance (/eventTypes, 2026-12-20)
              **dict.fromkeys(("double_play", "field_error", "field_out", "fielders_choice", "fielders_choice_out",
                               "force_out", "grounded_into_double_play", "triple_play", "sac_fly", "catcher_interf",
                               "batter_interference", "fan_interference", "sac_fly_double_play", "sac_bunt",
                               "sac_bunt_double_play"), 6)}
PBP_FIELDS = "allPlays,result,eventType,matchup,batter,id,pitcher,batSide,code,pitchHand"


def root() -> Path:
    return Path(get_settings().raw_archive_dir) / "mlb-research"


def _ints(stats: dict, fields: Iterable[str]) -> list[int]:
    return [int(stats.get(f) or 0) for f in fields]


def compact(box: dict, game: dict) -> dict:
    """The fields the engines use from one final boxscore + its schedule entry."""
    out: dict[str, Any] = {
        "pk": game["gamePk"], "date": game.get("officialDate"), "time": game.get("gameDate"),
        "season": int(game["season"]), "type": game.get("gameType"),
        "venue": (game.get("venue") or {}).get("id"), "dh": game.get("doubleHeader"),
    }
    for side in ("home", "away"):
        team = box["teams"][side]
        players = team.get("players") or {}
        batters, pitchers = {}, {}
        for pid in team.get("batters") or []:
            p = players.get(f"ID{pid}") or {}
            stats = (p.get("stats") or {}).get("batting") or {}
            if not stats.get("plateAppearances"):
                continue
            order = p.get("battingOrder")
            batters[str(pid)] = {"order": int(order) if order else None, **dict(zip(BAT_KEYS, _ints(stats, BAT_FIELDS)))}
        for i, pid in enumerate(team.get("pitchers") or []):
            stats = ((players.get(f"ID{pid}") or {}).get("stats") or {}).get("pitching") or {}
            pitchers[str(pid)] = {"seq": i, **dict(zip(PITCH_KEYS, _ints(stats, PITCH_FIELDS)))}
        out[side] = {
            "team": (team.get("team") or {}).get("id"),
            "runs": int(((game.get("teams") or {}).get(side) or {}).get("score") or 0),
            "starter": str(team["pitchers"][0]) if team.get("pitchers") else None,
            "batters": batters, "pitchers": pitchers,
        }
    return out


def plays(pbp: dict) -> list[list]:
    """Plate appearances only: baserunning events that end an inning are skipped."""
    out = []
    for play in pbp["allPlays"]:
        outcome = OUTCOME_OF.get((play.get("result") or {}).get("eventType"))
        if outcome is not None:
            m = play["matchup"]
            out.append([str(m["batter"]["id"]), str(m["pitcher"]["id"]), m["batSide"]["code"],
                        m["pitchHand"]["code"], outcome])
    return out


async def _get(client: httpx.AsyncClient, path: str, **params) -> dict:
    for attempt in range(4):
        try:
            resp = await client.get(f"{get_settings().mlb_stats_api_base_url}{path}", params=params)
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError):
            if attempt == 3:
                raise
            await asyncio.sleep(2 ** attempt)
    raise AssertionError("unreachable")


async def _archive(games: dict[int, dict], folder: Path, fetch, label: str) -> dict[str, int]:
    """Write fetch(game) for each game with no file yet; a failed game stays missing and is retried next run."""
    folder.mkdir(parents=True, exist_ok=True)
    todo = [g for pk, g in games.items() if not (folder / f"{pk}.json").exists()]
    sem = asyncio.Semaphore(CONCURRENCY)
    failed = 0

    async def one(game: dict) -> None:
        nonlocal failed
        async with sem:
            try:
                record = await fetch(game)
            except (httpx.HTTPError, ValueError, KeyError, IndexError):
                failed += 1
                return
            tmp = folder / f"{game['gamePk']}.json.tmp"
            tmp.write_text(json.dumps(record, separators=(",", ":")))
            tmp.replace(folder / f"{game['gamePk']}.json")

    await asyncio.gather(*(one(g) for g in todo))
    return {f"{label}_fetched": len(todo) - failed, f"{label}_failed": failed}


async def build(seasons: Iterable[int], base: Path | None = None) -> dict[int, dict[str, int]]:
    """Fetch every final regular-season game of each season not yet on disk."""
    base = base or root()
    summary: dict[int, dict[str, int]] = {}
    async with httpx.AsyncClient(timeout=30.0) as client:
        for season in seasons:
            sched = await _get(client, "/schedule", sportId=1, season=season, gameType="R")
            games = {g["gamePk"]: g for d in sched.get("dates", []) for g in d.get("games", [])
                     if (g.get("status") or {}).get("abstractGameState") == "Final"
                     and (g.get("status") or {}).get("codedGameState") != "C"}

            async def box(game: dict) -> dict:
                return compact(await _get(client, f"/game/{game['gamePk']}/boxscore"), game)

            async def pbp(game: dict) -> list[list]:
                return plays(await _get(client, f"/game/{game['gamePk']}/playByPlay", fields=PBP_FIELDS))

            summary[season] = {"final": len(games),
                               **await _archive(games, base / "games" / str(season), box, "box"),
                               **await _archive(games, base / "pbp" / str(season), pbp, "pbp")}
            print(f"mlb dataset {season}: {summary[season]}", flush=True)
        await _people(client, base)
    return summary


async def _people(client: httpx.AsyncClient, base: Path) -> None:
    """Bats/throws for every player in the dataset (cached; only new ids are fetched)."""
    path = base / "people.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    ids = set()
    for record in iter_games(base):
        for side in ("home", "away"):
            ids.update(record[side]["batters"])
            ids.update(record[side]["pitchers"])
    missing = sorted(ids - set(known))
    for i in range(0, len(missing), 100):
        chunk = missing[i:i + 100]
        data = await _get(client, "/people", personIds=",".join(chunk))
        for p in data.get("people") or []:
            known[str(p["id"])] = [(p.get("batSide") or {}).get("code"), (p.get("pitchHand") or {}).get("code")]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(known, separators=(",", ":")))
    tmp.replace(path)
    print(f"mlb dataset people: {len(known)} ({len(missing)} new)", flush=True)


def iter_games(base: Path | None = None, seasons: Iterable[int] | None = None):
    base = base or root()
    folders = sorted((base / "games").glob("*")) if seasons is None else [base / "games" / str(s) for s in seasons]
    for folder in folders:
        for path in sorted(folder.glob("*.json")):
            yield json.loads(path.read_text())


def load(seasons: Iterable[int], base: Path | None = None) -> tuple[list[dict], dict[str, list[str | None]]]:
    """(games in date order, people) for the engines."""
    base = base or root()
    games = sorted(iter_games(base, seasons), key=lambda g: (g["time"] or "", g["pk"]))
    for g in games:
        path = base / "pbp" / str(g["season"]) / f"{g['pk']}.json"
        g["plays"] = json.loads(path.read_text()) if path.exists() else []
    people_path = base / "people.json"
    people = json.loads(people_path.read_text()) if people_path.exists() else {}
    return games, people
