# MLB model plan and men's college basketball feasibility (2026-12-17)

Both follow the same rule as everything else here: research first, frozen
pregame forecasts, graded against the market, and promoted only by the
owner after `promotion_review` says the evidence is there.

## MLB player-prop model

### What exists (checked live 2026-12-17)

| Data | Coverage |
| --- | --- |
| Schedule and scores (MLB Stats API) | 2025 and 2026, regular season + postseason |
| Box scores | 2025-2026: 107k batter games (hits, TB, HR, R, RBI, BB, K, PA, SB...), 43k pitcher games (K, outs, ER, H, BB, GS) |
| Player props | Only from 2026-09-04 (when MLB ingestion started): ~290 games, mostly hits / total bases / pitcher K (SGO Bovada + ESPN BET, Underdog one weekend, DK/BetMGM/Caesars parlay feeds) |
| Game lines | Pinnacle + Bovada, 2026-09-04 to the World Series (~290 games) |
| Roster status, venue, weather | Yes (mlb_availability, event_weather) |
| Probable pitchers, confirmed lineups, handedness | **Not captured** |
| MLB on the prop board | No; no MLB model exists |

So the box-score history is deep enough to build and backtest a model, but
the prop-market history is only two months - enough to sanity-check, not to
qualify anything. Qualification has to be prospective from Opening Day.

### Model

1. **Batters (hits, total bases, HR, runs, RBI, walks, strikeouts).**
   Expected plate appearances from lineup slot x per-PA outcome rates
   (single/double/triple/HR/BB/K), each rate shrunk toward the league by
   empirical Bayes, adjusted for the opposing starter (handedness, K and
   contact rates), the bullpen share of PAs, park (factors computed from our
   own box scores) and weather. Simulate PAs to get the full distribution,
   so P(over) at any line comes out directly.
2. **Starting pitchers (strikeouts, outs, hits/ER allowed).** Expected
   batters faced from the pitcher's recent outs/leash, x K% against the
   opposing lineup's K% by handedness.
3. **Game model.** Deprioritised: Elo already exists and MLB moneylines are
   hard to beat. Revisit only if the prop engine shows edge.

### Phases

| When | Work |
| --- | --- |
| Dec-Jan | Backfill 2021-2024 box scores from MLB Stats API (same ingester). Add handedness (people endpoint) and park factors. |
| Jan | Build batter + pitcher engines; walk-forward backtest on 2025-26 box scores (log loss / calibration vs naive season-average baselines). |
| Feb (spring training) | Capture probable pitchers and posted lineups (schedule `hydrate=probablePitcher,lineups`). Verify Pinnacle MLB player props (as done for NHL 2026-12-17) and add them. |
| Opening Day | MLB on the prop board (market consensus + engine as research). Freeze each game's forecasts after lineups post and before first pitch, like the NBA freeze. Register in `promotion_review` against the no-vig market. |
| ~6 weeks in | First promotion-review verdict (target: >= 1,500 graded player props across >= 150 games). |

### Risks

- Lineups post 2-4 hours before first pitch; forecasts made earlier must
  carry lineup uncertainty or wait.
- Openers, bullpen games and doubleheaders break "starter" assumptions.
- Pre-Opening-Day market data is too thin to tell us whether the engine
  beats books; don't read anything into the Sept-Oct sample.

### MLB engine status (v0-v2, 2026-12-20)

**Data.** The Dec-Jan backfill went to a research archive, not production
tables: `production player_game_stats` has no batting-order slot, starter,
batters faced, HBP, venue or handedness. `scripts/build_mlb_dataset.py`
(restartable) wrote one compact record per final regular-season game to
`<raw_archive_dir>/mlb-research/` (`src/services/mlb_dataset.py`):
14,577 games for 2021-2026, 0 failures, plus bats/throws for 2,944
players. Park factors come from these box scores (venue outcome rates
over league, shrunk by 4,000 PA).

**Engine** (`src/services/mlb_engine.py`, research only, nothing served):
- seven-outcome per-PA rates for batters and pitchers, shrunk per outcome;
- odds-ratio matchup with park factors;
- the opposing starter for the first ~N PAs (from his batters-faced
  distribution), relievers' rates after that;
- exact stat distributions over the lineup slot's PA distribution;
- starter strikeouts against the actual lineup in order.

**Walk-forward backtest** (`scripts/research_mlb_engine.py`): 2025-26, every
lineup starter (87,427) and starting pitcher (9,718), state updated a date
at a time. Log loss, lower is better. "Naive" is the player's own recent
rate, shrunk to the league.

| Event | Base rate | v0 | v1 | Naive | League |
| --- | --- | --- | --- | --- | --- |
| Hits over 0.5 | 0.609 | 0.6629 | 0.6623 | 0.6658 | 0.6691 |
| Hits over 1.5 | 0.217 | 0.5161 | 0.5159 | 0.5193 | 0.5234 |
| Total bases over 1.5 | 0.353 | 0.6422 | 0.6419 | 0.6456 | 0.6494 |
| HR over 0.5 | 0.116 | 0.3501 | 0.3500 | 0.3517 | 0.3591 |
| Batter K over 0.5 | 0.615 | 0.6411 | 0.6409 | 0.6472 | 0.6666 |
| Starter K over 4.5 | 0.507 | 0.6327 | 0.6224 | 0.6476 | - |
| Starter K over 5.5 | 0.355 | 0.5889 | 0.5825 | 0.6022 | - |
| Starter K, whole distribution (RPS) | - | 1.2606 | 1.2316 | 1.2859 | - |

- **Results:** both versions beat both baselines on every event. Beating
  naive is necessary, not sufficient: the bar that matters is the no-vig
  market, from Opening Day.
- **Tuning (v0):** a grid on 2024 (season decay 0.4/0.6/0.8, prior scale
  0.5/1/2) was flat, spanning 0.5618-0.5622. The defaults (0.6, 1.0) won.
  v1 was not re-tuned.

**v1 fixes (2026-12-19).** A 2025 diagnostic showed both v0 biases came
from structure, not rates.

**Bias 1: hits over 0.5 ran ~1.7 points high in every bin.**
- *Cause:* the predicted means were right (PA 4.03 vs 4.03, hits 0.897
  vs 0.887). Given the PA count, the model was badly off: hitless with
  2 PA 0.61 predicted vs 0.72 actual, with 5 PA 0.28 vs 0.22. Team
  offence that day drives both PA count and hit rate.
- *Fix:* forecasts mix over the team's PAs in the game (8 bins). Each bin
  has its own slot PA distribution and outcome multiplier. A stronger
  lineup tilts the weights toward more PAs, and the matchup's mean is
  kept.
- *Calibration now:* 0.529/0.528, 0.580/0.578, 0.613/0.614, 0.641/0.641,
  0.678/0.686 (predicted/actual by quintile).

**Bias 2: starter strikeouts averaged 4.90 predicted vs 4.74 actual.**
- *Cause:* batters faced ran 0.3 high, worst in a pitcher's first start
  of the season (21.5 predicted vs 17.8 actual). K per batter faced ran 3%
  high because last season's counts carried a higher-strikeout league.
- *Fix:*
  - past seasons' counts are rescaled to this season's league;
  - workload is the league's current workload (early season: last
    season's same stretch);
  - a pitcher's own starts are rescaled to that workload, and openers
    get a short prior;
  - batters faced follows the empirical actual/expected spread
    (left-skewed: early exits) instead of a normal.
- *Now:* batters faced 21.90 vs 21.92, strikeouts 4.77 vs 4.74. RPS
  improved 2.3%, the biggest gain in either version.

**v2: left/right matchups (2026-12-20), strikeouts only.**
- *Data:* play-by-play for all 14,577 games (batter, pitcher, sides, outcome
  per plate appearance), in `mlb-research/pbp/`.
- *Method:* the league rate for batter type (L/R/switch) x pitcher hand,
  relative to what each player's overall rate already contains given the
  hands he has faced, plus his own split shrunk by 1,500 PA. Bullpen PAs use
  the mix of hands relievers show that batter type.
- *Test:* `research_mlb_engine.py --platoon` at commit "left/right matchups
  (all stats)"; prior chosen on 2024, graded on 2025-26. Change in loss vs v1,
  95% CI resampling days:

| Stat | 2024 (tuning) | 2025-26 (test) | 95% CI (test) |
| --- | --- | --- | --- |
| Batter K over 0.5 | -0.00043 | -0.00049 | [-0.00062, -0.00035] |
| Starter K (RPS) | -0.00012 | -0.00067 | [-0.00147, +0.00010] |
| Hits over 0.5 | +0.00015 | +0.00005 | [-0.00004, +0.00016] |
| Hits over 1.5 | +0.00004 | +0.00006 | [-0.00004, +0.00016] |
| Total bases over 1.5 | +0.00005 | +0.00010 | [-0.00005, +0.00025] |
| HR over 0.5 | -0.00006 | +0.00002 | [-0.00014, +0.00018] |

- *Decision:* only batter and starter strikeouts use it; everything else is
  v1. Starter strikeouts are a lean, not proven. Final 2025-26 scores: batter
  K 0.6404 (v1 0.6409), starter K RPS 1.2309 (v1 1.2316). The gain is small:
  about 8% of the gap v1 had already opened over the naive baseline for batter
  strikeouts.
- **Not yet:** weather, umpires, lineup uncertainty.

## Men's college basketball (NCAAB) - feasibility

**Verdict: feasible before Selection Sunday (mid-March 2027).** Free data
covers what a bracket model needs, and the code path is the existing ESPN
one (`espn_sports`), not a new provider.

### Data (checked live 2026-12-17)

- **ESPN scoreboard** (`basketball/mens-college-basketball`, `groups=50` =
  Division I): every game with scores, ~150 games on a February Saturday.
  NCAA tournament games carry `tournamentId` 22, seeds in
  `curatedRank.current`, and region/round in the game note - verified for
  2010, 2019, 2021, 2024 and 2026 (2020 tournament cancelled).
- **ESPN summary**: full team and player box scores (FG/3P/FT, rebounds,
  turnovers... enough to estimate possessions) plus `pickcenter` closing
  spread/total - present in 2015 (numberFire/TeamRankings) and 2026
  (DraftKings).
- **Pinnacle** (guest API, league 493 "NCAA"): current game lines and the
  "2027 Men's NCAA Tournament Winner" futures market - the benchmark for
  title odds.
- **The Odds API** `basketball_ncaab`: a documented sport key, not yet tried
  on our key; it would share the existing quota.
- Optional cross-check: Kaggle's March Machine Learning Mania dataset
  (results since 1985, seeds) - needs the owner's Kaggle login to download.

### Build

1. **Ingestion (~1 week).** `ncaab` sport code (fits `sport` varchar(8));
   ESPN base URL + `groups=50`; `config/team_aliases/ncaab.yaml` generated
   from ESPN's live teams endpoint (~360 teams; keys quoted per constraint
   #24); team box scores via the existing ESPN result path; a polite
   historical backfill (~150 scoreboard dates and ~5,500 summaries per
   season; 10 seasons is roughly a day of fetching at a gentle rate).
2. **Team ratings (~1-2 weeks).** Opponent- and venue-adjusted offensive and
   defensive efficiency (points per possession, ridge regression - the
   public KenPom/Torvik method) plus tempo; win probability from the
   rating gap, calibrated on past neutral-site games.
3. **Bracket simulator.** 50k tournament simulations -> each team's odds
   of reaching each round. Compared against seed-only baselines, closing
   spreads, and Pinnacle's title futures.
4. **Bracket-challenge optimiser.** Bracket pools reward being right *and*
   different. After Selection Sunday, combine round-by-round odds with
   public pick rates (ESPN publishes "who picked whom") and pool size to
   choose picks that maximise the chance of winning the pool, not just
   expected points. Small pools: near-chalk. Large pools: contrarian
   champion/Final Four picks with real but under-picked odds.

### Evidence and limits

- Backtest on every tournament 2010-2025 (~950 games): log loss and bracket
  points vs seed-chalk and vs closing spreads, with each season's ratings
  frozen at Selection Sunday (no lookahead).
- Live from mid-January: grade regular-season game forecasts against
  Pinnacle closing lines in the same research/promotion pipeline.
- ~67 tournament games a year means the tournament alone can't prove an
  edge in one season. The realistic aim is "better than chalk and
  pool-size-aware", not a guaranteed bracket win.
- Player props for NCAAB: skip - markets are thin and limited.

### Timeline to Selection Sunday

| Weeks from now | Milestone |
| --- | --- |
| 1 | Ingestion live for the current season + historical backfill running |
| 3 | Ratings + backtest on 2010-2025 tournaments |
| 4 (mid-Jan) | Live game forecasts graded vs Pinnacle; title odds vs futures |
| ~12 (Selection Sunday) | Bracket simulation + pool optimiser on the real field |

## NCAAB ingestion status (2026-12-18)

Live as research sport `ncaab` (`settings.research_sports`; deliberately
not in `supported_sports`, so no published signals, daily evaluation, prop
board, freshness checks or Odds API spend):

- ESPN Division I scoreboard in the regular ESPN sync: schedule, scores,
  neutral site, `games.event_note` (tournament / region / round), poll rank
  or tournament seed as `team_game_stats.curated_rank`, scoreboard odds
  (DraftKings via ESPN) as live lines, baseline Elo.
- `fantasy.sync_ncaab_box` every 30 min: team box scores (FG/3P/FT made and
  attempted, offensive/defensive rebounds, turnovers, ...; enough for
  possessions) and pickcenter closing spread/total for newly final games.
- `scripts/backfill_ncaab.py`: seasons 2010-2027 scores, one Elo replay,
  then box scores newest season first (~90k summaries at ~4 requests/s).
- Pinnacle/Bovada NCAAB lines are not ingested yet: their team names
  ("Cal Irvine", "Charlotte U") need a name map first. Needed later for
  the title-futures benchmark.

## NCAAB model status (2026-12-18)

Research only (artifact `ncaab-eff-v1`); nothing is served.

- **Ratings** (`src/services/ncaab_ratings.py`): opponent- and venue-adjusted
  offensive/defensive efficiency per 100 possessions plus tempo, weighted
  ridge regressions (the public KenPom/Torvik method), primed with last
  season's final ratings times a carryover. Possessions from team box
  scores; missing box scores are imputed from the tempo fit.
  `P(win) = Phi(margin / sigma)`.
- **Bracket** (`src/services/ncaab_bracket.py`): exact round-by-round
  advancement odds (the closed form of infinite simulations), the bracket
  with the highest expected ESPN score, and grading against results.
- **Backtest** (`scripts/research_ncaab_model.py`): hyper-parameters tuned on
  2011-2017 regular seasons (weekly walk-forward refits), graded on
  2018-2026 regular seasons and on every tournament 2010-2026, ratings frozen
  the day before the First Four. Baselines: seed-only logistic (fitted
  leave-one-season-out), the serving Elo, and the closing spread (ESPN
  pickcenter; none exists for 2024-2025).
- **Live** (`src/services/ncaab_forecasts.py`, task `fantasy.ncaab_forecasts`
  every 2 h): each day's games get one frozen home-win probability from
  ratings fitted on every earlier day; the promotion review grades them
  against the closing spread, clustered by game day (verdict after 30 days).
  The current table is written to `raw/ncaab-ratings/latest.json`.

### Unplayed games (2026-12-20)

ESPN reports postponed, cancelled and suspended games as state "post", and
completes some games without a score. 1,740 of these were stored as 0-0
finals, and both the efficiency ratings and Elo counted them (about 900 in
2021, 376 in 2022, 5-74 in most other seasons). They are now `cancelled`,
10 undated finals have dates, and the Elo replay that they blocked has run.

Backtest re-run with the same settings (`--quick`), before -> after:
all games 0.5704 -> 0.5487 (mostly because the fake games are no longer
graded); with a closing line 0.5510 -> 0.5507 (market 0.5417); tournament
0.5521 -> 0.5517; tournament with a line 0.552 -> 0.551 (market 0.556, CI
[-0.013, +0.004]). Settings were not re-tuned. Forecasts frozen before
2026-12-20 used the old ratings and stay in the prospective record.

### Re-tuned on clean data: `ncaab-eff-v2` (2026-12-21)

Full grid on 2011-2017 again (carryover now up to 1.2 because 1.0 had won on
the edge). Same winner: prior 4 games, carryover 1.0, no half-life. Only
sigma moved, 11.12 -> 11.86 (the fake 0-0 games had made margins look
tighter). Version bumped to `ncaab-eff-v2`, which starts a new prospective
record; the v1 record stays.

| Test | v1 settings | v2 |
| --- | --- | --- |
| Regular season 2018-26, all | 0.5487 | 0.5483 |
| With closing line (market 0.5417) | 0.5507 | 0.5502 |
| Tournament games | 0.5517 | 0.5518 |
| Tournament with line (market 0.5562) | 0.551 | 0.5509, CI [-0.013, +0.003] |

Pools (same 2010-2026 backtest, realised P(first)):

| Others | Fair | Max points | Optimised | Optimised, ESPN seasons 2023-26 |
| --- | --- | --- | --- | --- |
| 10 | 9.1% | 21.2% | 21.1% | 5.4% (max points 6.5%) |
| 50 | 2.0% | 2.5% | 3.1% | 11.9% (one 2026 win) |
| 250 | 0.4% | 0.0% | 0.0% | 0.0% |

### March Madness dry run (2026-12-21)

`scripts/ncaab_pool.py --pool-size 25` with v2 ratings, run on the
production server against ESPN's real bracket and pick rates for 2023-2026
(ratings as of 2026-03-17 for 2026, 03-13 for the others). Every team
matched and each run took about 8 s. Recommended champions: Houston (2023,
2024), Duke (2025), Michigan (2026, who won).

Why the pools look bad on ESPN seasons: one result per season decides
everything, and that result is whether the picked champion wins. In 2023-25
the model's champion (Houston, Houston, Duke) lost, so every entry scored
near zero; the optimiser made the same pick as max points in most of them.
Four seasons cannot separate skill from luck here.

The real finding is in all 16 seasons: the optimiser's own P(win) is too
high (10 others: 25.5% estimated vs 21.1% realised; 50: 7.4% vs 3.1%; 250:
2.4% vs 0.0%). The simulation treats the model's probabilities as true, so
it overrates its edge over the public, most in big pools. Possible fix
before March: shrink the simulated probabilities toward seed or market odds,
then check the estimate against the realised share.

**Fix (same day): the pool simulation shrinks toward seeds.** The simulated
odds use trust x model log-odds + (1 - trust) x seed log-odds
(`ncaab_pool.shrink`, seed slope 0.15). In the backtest, each season's slope
was fitted on the other seasons. Sweep over all 16 seasons (`research_ncaab_model.py
--quick`, section `pools`), optimised entry:

| Trust | Tournament game log loss | 10 others: est / real | 50 others: est / real | 250 others: est / real |
| --- | --- | --- | --- | --- |
| 1.0 (old) | 0.5518 | 25.5% / 21.1% | 7.4% / 3.0% | 2.4% / 0.0% |
| **0.8 (chosen)** | 0.5528 | 22.8% / 20.5% | 6.1% / 5.0% | 1.9% / 0.0% |
| 0.6 | 0.5558 | 20.5% / 24.7% | 5.1% / 2.5% | 1.5% / 0.0% |
| 0.4 | 0.5609 | 18.8% / 24.2% | 4.4% / 0.2% | 1.5% / 0.0% |

0.8 brings the estimate closest to the realised share in 10- and 50-entry
pools for a game log-loss cost of 0.001. Seed odds add nothing to single games,
so the gain is only in the selection effect. Caveats: one champion per
season makes the realised share noisy (standard error about 6 points at 10
others, 3 at 50), so the original gap was itself within noise. No setting
fixes big pools, where the estimate stays about 2% against 0 wins in 16
seasons; treat P(win) for pools over about 50 entries as an upper bound.
2026 dry run after the change: same picks (Michigan), P(win) 12.2% -> 10.9%
in a 26-entry pool.

### Tried and rejected: blowout damping (2026-12-18)

`Params.blowout_cap` / `blowout_slope` damp per-100 margins beyond a cap
(`research_ncaab_model.py --blowout`). The best setting (cap 30, slope 0.5)
gave train log loss 0.5296 vs 0.5297 and the same TEST numbers vs the market
(0.551 vs 0.542), so `ncaab-eff-v1` keeps no damping.

### Book lines (2026-12-18)

Pinnacle (league 493) and Bovada (`basketball/college-basketball`) NCAAB
lines are now polled (live line type). College names are matched to ESPN
games by schedule (`src/ingest/college_names.py`), which also fixed NCAAF:
before, Pinnacle had written 202 NCAAF rows in 4,751 polls and Bovada none.
A dry run on 2026-12-18 matched 31/31 Pinnacle and 30/30 Bovada NCAAB games
and every NCAAF game in the schedule window.

### Pool optimiser (2026-12-18)

`src/services/ncaab_pool.py`, `scripts/ncaab_pool.py`. The target is P(finish
first) among N other entries, not expected points. The tournament is
simulated from the model (20k runs). Opponents are sampled from ESPN
Tournament Challenge pick rates per team per round, which the gambit API
serves for 2023-2026 (`tournament-challenge-bracket-{season}`, millions of
brackets) and which go live on Selection Sunday. Given a simulated
tournament, first-place share against N i.i.d. opponents is exact from
their score distribution, ties split. Candidates are max-expected-points
brackets under p * (p / public)^lambda, with each plausible champion
forced; the best P(win) is chosen.

The same API gives regions, seeds and the Final Four pairing (regions 1/2
and 3/4 meet), so nothing is entered by hand. Run it after the First Four:
before then ESPN holds "TBD" slots and the script refuses. Usage is
`docker compose exec -T -e PYTHONPATH=/app evaluation python
scripts/ncaab_pool.py --pool-size 25`. Dry run: `--season 2026 --as-of 2026-03-17`.

Backtest, 2010-2026 (`research_ncaab_model.py`, section `pools`): ratings
are frozen before the First Four, graded on the real result against 4,000
sampled opponents. Opponents follow real ESPN rates for 2023-2026. Before
that they follow a stand-in fitted to those seasons, logistic(0.119 * seed
gap + 0.589 * net gap / 10), round-rate RMSE 0.041; the public mostly
follows team quality.

| Pool (others) | Fair share | Max points, realised | Optimised, realised | Model's own estimate (optimised) |
| --- | --- | --- | --- | --- |
| 10 | 9.1% | 21.0% | 21.2% | 27.1% |
| 50 | 2.0% | 2.5% | 4.6% | 8.2% |
| 250 | 0.4% | 0.0% | 0.2% | 2.6% |

(Third run, 2026-12-20. The first used draft rating settings; the second
still counted 1,740 unplayed games as 0-0 finals, see "Unplayed games".)

- **10-entry pools:** the model's brackets won about twice the fair
  share over 16 tournaments. The optimiser mostly picks the same bracket as
  max-points; gain CI [-0.007, +0.010].
- **Real ESPN opponents (2023-26):** BELOW the fair share: optimised 5.1%
  vs max-points 6.0% (fair 9.1%). The second run had said 10.5%; that came
  from one season (2023) and vanished with the data fix. The twofold edge
  above rests on the stand-in opponents.
- **50-entry pools:** the optimised gain is mostly one season, Michigan
  2026 (a 48% share). Season-clustered CI [-0.018, +0.086]: unproven.
- **250-entry pools:** nothing won; the tournament lottery dominates.
- **The model's own P(win) is optimistic**, increasingly so with pool size.
  It assumes it knows more than the public, and in March it is only level
  with the closing line. Read it as a ranking of brackets, not a forecast.
