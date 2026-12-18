"""NCAA tournament bracket math (research sport ``ncaab``).

A bracket is 64 slots in bracket order: four regions of 16, each in the
standard seed order (1, 16, 8, 9, 5, 12, ...), with the regions ordered so
that regions 0/1 and 2/3 meet in the national semifinals. A slot holds one
team, or two for a First Four game. Round r (1..6) is played inside blocks
of 2**r slots; the node (r, k) covers slots [k * 2**r, (k + 1) * 2**r).

- ``advancement`` gives each team's exact probability of winning each round
  from a pairwise win-probability function - the closed form of running
  infinitely many tournament simulations (games assumed independent).
- ``best_bracket`` picks the bracket with the highest expected score under a
  points table (exact dynamic programme over the tree).
- ``actual_winners`` / ``score`` grade picks against what happened.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

REGION_SEED_ORDER = (1, 16, 8, 9, 5, 12, 4, 13, 6, 11, 3, 14, 7, 10, 2, 15)
ESPN_POINTS = (10, 20, 40, 80, 160, 320)  # ESPN Tournament Challenge, per correct pick in rounds 1..6
ROUNDS = ("R32", "S16", "E8", "F4", "Final", "Champion")  # what winning round r earns

WinProb = Callable[[str, str], float]  # P(a beats b) on a neutral floor


@dataclass(frozen=True)
class Bracket:
    slots: tuple[tuple[str, ...], ...]
    seeds: dict[str, int]
    regions: tuple[str, str, str, str]

    def __post_init__(self) -> None:
        if len(self.slots) != 64 or any(not 1 <= len(s) <= 2 for s in self.slots):
            raise ValueError("a bracket needs 64 slots of one or two teams")

    def slot_of(self) -> dict[str, int]:
        return {t: i for i, s in enumerate(self.slots) for t in s}

    def teams(self) -> list[str]:
        return [t for s in self.slots for t in s]


def build(regions: list[tuple[str, dict[str, int]]]) -> Bracket:
    """Bracket from four (region name, {team: seed}) entries in semifinal order.
    Two teams with the same seed in one region share a First Four slot."""
    if len(regions) != 4:
        raise ValueError("need exactly four regions")
    slots: list[tuple[str, ...]] = []
    seeds: dict[str, int] = {}
    for name, teams in regions:
        by_seed: dict[int, list[str]] = {}
        for team, seed in teams.items():
            by_seed.setdefault(seed, []).append(team)
            seeds[team] = seed
        for seed in REGION_SEED_ORDER:
            entry = by_seed.get(seed)
            if not entry or len(entry) > 2:
                raise ValueError(f"region {name}: seed {seed} has {len(entry or [])} teams")
            slots.append(tuple(sorted(entry)))
    return Bracket(tuple(slots), seeds, tuple(n for n, _ in regions))  # type: ignore[arg-type]


def advancement(bracket: Bracket, p: WinProb) -> dict[str, list[float]]:
    """probs[team][r]: r=0 P(holds its first-round slot, i.e. survives the First
    Four), r=1..6 P(wins round r). probs[team][6] is the title probability."""
    cache: dict[tuple[str, str], float] = {}

    def win(a: str, b: str) -> float:
        if (a, b) not in cache:
            cache[(a, b)] = p(a, b)
            cache[(b, a)] = 1.0 - cache[(a, b)]
        return cache[(a, b)]

    reach: dict[str, list[float]] = {}
    for slot in bracket.slots:
        if len(slot) == 1:
            reach[slot[0]] = [1.0]
        else:
            a, b = slot
            reach[a], reach[b] = [win(a, b)], [win(b, a)]
    for r in range(1, 7):
        size, half = 2**r, 2 ** (r - 1)
        for start in range(0, 64, size):
            left = [t for s in bracket.slots[start : start + half] for t in s]
            right = [t for s in bracket.slots[start + half : start + size] for t in s]
            for side, other in ((left, right), (right, left)):
                for t in side:
                    reach[t].append(reach[t][r - 1] * sum(reach[o][r - 1] * win(t, o) for o in other))
    return reach


def best_bracket(bracket: Bracket, probs: dict[str, list[float]],
                 points: tuple[int, ...] = ESPN_POINTS,
                 champion: str | None = None) -> tuple[dict[tuple[int, int], str], float]:
    """Picks {(round, node): team} maximising expected points, and that expectation;
    with `champion`, the best bracket that has that team winning it all."""
    # value[(r, k)][team] = best expected points inside node (r, k) given `team` wins it
    value: dict[tuple[int, int], dict[str, float]] = {
        (0, k): {t: 0.0 for t in slot} for k, slot in enumerate(bracket.slots)
    }
    for r in range(1, 7):
        for k in range(64 >> r):
            left, right = value[(r - 1, 2 * k)], value[(r - 1, 2 * k + 1)]
            best_left, best_right = max(left.values()), max(right.values())
            node = {t: v + best_right + points[r - 1] * probs[t][r] for t, v in left.items()}
            node.update({t: v + best_left + points[r - 1] * probs[t][r] for t, v in right.items()})
            value[(r, k)] = node
    picks: dict[tuple[int, int], str] = {}

    def assign(r: int, k: int, team: str) -> None:
        picks[(r, k)] = team
        if r == 1:
            return
        for child in (2 * k, 2 * k + 1):
            node = value[(r - 1, child)]
            assign(r - 1, child, team if team in node else max(node, key=node.__getitem__))

    root = value[(6, 0)]
    champion = champion or max(root, key=root.__getitem__)
    assign(6, 0, champion)
    return picks, root[champion]


def actual_winners(bracket: Bracket, results: list[tuple[str, str]]) -> dict[tuple[int, int], str]:
    """{(round, node): winner} from (winner, loser) pairs. Rounds come from the
    slots, not dates or notes; a team seen in a later game is credited with the
    earlier rounds, so a missing game (or a no-contest) does not lose a node."""
    slot = bracket.slot_of()
    reached: dict[str, int] = {}
    for winner, loser in results:
        if winner not in slot or loser not in slot:
            continue
        sw, sl = slot[winner], slot[loser]
        r = next((r for r in range(7) if sw >> r == sl >> r), 0)
        reached[winner] = max(reached.get(winner, 0), r)
        reached[loser] = max(reached.get(loser, 0), r - 1)
    out = {}
    for team, r_max in reached.items():
        for r in range(1, r_max + 1):
            out[(r, slot[team] >> r)] = team
    return out


def score(picks: dict[tuple[int, int], str], actual: dict[tuple[int, int], str],
          points: tuple[int, ...] = ESPN_POINTS) -> tuple[int, list[int]]:
    """(total points, correct picks per round)."""
    correct = [0] * 6
    for (r, k), team in picks.items():
        if actual.get((r, k)) == team:
            correct[r - 1] += 1
    return sum(c * pts for c, pts in zip(correct, points)), correct
