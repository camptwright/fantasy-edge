"""Match a sportsbook's college game to the ESPN-scheduled Game.

Books name college teams by school ("Alabama", "Miami Florida", "Central
Florida"); ESPN's names are location + mascot ("Alabama Crimson Tide", "Miami
Hurricanes", "UCF Knights"), and the alias files only carry ESPN
abbreviations - so ``resolve_team`` rejected almost every Pinnacle/Bovada
college name and their NCAAF lines were silently dropped (Pinnacle: 202 rows
in 4,751 polls; Bovada: none - found 2026-12-18).

A book event is matched on the schedule instead: games within a day of the
book's kickoff whose two ESPN names start with the two book names
(normalised, plus ``SYNONYMS`` for schools whose ESPN name differs). The
opponent and kickoff disambiguate prefixes like Alabama / Alabama State. Only
a unique match is trusted; a match with home and away swapped (books list
neutral-site games either way round) is returned flagged so callers swap
the sides of their per-side prices.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.models.facts import Game
from src.models.identity import Team

COLLEGE_SPORTS = frozenset({"ncaaf", "ncaab"})
WINDOW = timedelta(hours=24)

# Book school name (normalised) -> ESPN name prefixes (normalised) it may stand for.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "central florida": ("ucf",),
    "mississippi": ("ole miss",),
    "miami florida": ("miami hurricanes",),
    "miami fl": ("miami hurricanes",),
    "miami ohio": ("miami oh",),
    "middle tennessee state": ("middle tennessee",),
    "appalachian state": ("app state",),
    "connecticut": ("uconn",),
    "massachusetts": ("umass",),
    "southern california": ("usc",),
    "southern methodist": ("smu",),
    "texas christian": ("tcu",),
    "brigham young": ("byu",),
    "louisiana state": ("lsu",),
    "nevada las vegas": ("unlv",),
    "alabama birmingham": ("uab",),
    "texas el paso": ("utep",),
    "texas san antonio": ("utsa",),
    "florida international": ("fiu",),
    "north carolina state": ("nc state",),
    "southern mississippi": ("southern miss",),
    "pittsburgh": ("pitt",),
    "sam houston state": ("sam houston",),
    "louisiana lafayette": ("louisiana ragin",),
    "ul lafayette": ("louisiana ragin",),
    "louisiana monroe": ("ul monroe",),
    "virginia commonwealth": ("vcu",),
    "maryland baltimore county": ("umbc",),
    "north carolina charlotte": ("charlotte",),
    "long island": ("long island university",),
    "arkansas little rock": ("little rock",),
    "saint marys ca": ("saint marys",),
    "college of charleston": ("charleston",),
    "coll charleston": ("charleston",),
}
UC_CAMPUSES = ("irvine", "riverside", "davis", "santa barbara", "san diego")


def normalise(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\(#\d+\)", " ", text)  # Bovada appends rankings: "Florida (#7)"
    text = text.replace("&", " and ")
    text = re.sub(r"['.()]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _prefixes(book_name: str) -> tuple[str, ...]:
    base = normalise(book_name)
    out = [base, *SYNONYMS.get(base, ())]
    first, _, rest = base.partition(" ")
    if first in ("st", "saint") and rest:  # ESPN: "St. John's" but "Saint Peter's"
        out.append(("saint " if first == "st" else "st ") + rest)
    if first == "cal" and rest in UC_CAMPUSES:  # "Cal Irvine" -> "UC Irvine"
        out.append("uc " + rest)
    if base.endswith(" college") and base != "college":  # "Le Moyne College" -> "Le Moyne Dolphins"
        out.append(base[: -len(" college")])
    return tuple(out)


def names_match(book_name: str, espn_name: str) -> bool:
    espn = normalise(espn_name)
    return any(espn == p or espn.startswith(p + " ") for p in _prefixes(book_name))


@dataclass(frozen=True)
class _Fixture:
    game: Game
    home: str
    away: str


class CollegeMatcher:
    """Upcoming games of one sport, loaded once per poll."""

    def __init__(self, fixtures: list[_Fixture]) -> None:
        self.fixtures = fixtures
        self.unmatched: set[str] = set()

    @classmethod
    async def load(cls, db: AsyncSession, sport: str, kickoffs: list[datetime]) -> CollegeMatcher:
        if not kickoffs:
            return cls([])
        home, away = aliased(Team), aliased(Team)
        rows = (await db.execute(
            select(Game, home.name, away.name)
            .join(home, Game.home_team_id == home.id)
            .join(away, Game.away_team_id == away.id)
            .where(Game.sport == sport, Game.game_time.is_not(None),
                   Game.game_time >= min(kickoffs) - WINDOW, Game.game_time <= max(kickoffs) + WINDOW)
        )).all()
        return cls([_Fixture(g, h, a) for g, h, a in rows])

    def match(self, home_name: str, away_name: str, kickoff: datetime | None) -> tuple[Game, bool] | None:
        """(game, swapped) for the unique game the book event names, else None."""
        if kickoff is None:
            return None
        found = []
        for f in self.fixtures:
            gap = abs((f.game.game_time - kickoff).total_seconds())
            if gap > WINDOW.total_seconds():
                continue
            if names_match(home_name, f.home) and names_match(away_name, f.away):
                found.append((gap, f.game, False))
            elif names_match(home_name, f.away) and names_match(away_name, f.home):
                found.append((gap, f.game, True))
        if not found:
            self.unmatched.add(f"{away_name} @ {home_name}")
            return None
        found.sort(key=lambda x: x[0])
        if len(found) > 1 and found[0][0] == found[1][0]:
            return None
        return found[0][1], found[0][2]


SWAP = {"home": "away", "away": "home"}


def oriented(rows: list[dict], swapped: bool) -> list[dict]:
    """Per-side price rows in the Game's orientation (each side carries its own handicap)."""
    if not swapped:
        return rows
    return [{**r, "side": SWAP.get(r["side"], r["side"])} for r in rows]
