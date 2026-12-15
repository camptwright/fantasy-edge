# Anytime-TD scorer lab (2026-12-14)

Page data: `/experiments/td-scorers`. Hourly task: `fantasy.td_scorer_lab`
(evaluation queue). Code: `src/services/td_scorer_lab.py`. Research only:
nothing here feeds bets, decisions or the prop board.

## Why now

The October anytime-TD research (`2026-10-18-td-market-research.md`) said to
decide at weeks 9-10. Rerun on 2026-12-14 with weeks 6-14 (128 games):

| Source | Log loss | vs v2 (95% CI, game bootstrap) |
|---|---|---|
| v2 | 0.4265 | n/a |
| Market, Pinnacle-adjusted | 0.4236 | -0.0029 (-0.0084, +0.0023) |
| 50/50 blend of v2 and market rates | | -0.0038 (-0.0069, -0.0008) |
| v1 | 0.4411 | +0.0146 (+0.0082, +0.0206) |

Neither the market nor v2 wins outright, but they are wrong in different
places. v2 has drifted underconfident on likely scorers: in the 50%+ band it
says 0.53 against 0.62 observed. The market is calibrated there.

## Recipe `td_scorer_market_blend_v1`

Expected rush + receiving TDs = `w * market + (1 - w) * v2`, with
`P(TD) = 1 - exp(-lambda)`. The market rate is the de-vigged price (Pinnacle's
two-sided quote, other books shifted to it in log-odds: DraftKings -0.081,
BetMGM -0.095, Caesars -0.107). No price: v2 alone.

Weights per position were chosen leave-one-week-out on 2,530 priced
player-games (no fold saw its own week), then refit on all weeks and frozen:

| Position | Market weight | Fold range |
|---|---|---|
| QB | 0.75 | 0.31-1.00 |
| RB | 1.00 | 1.00 every fold |
| WR | 0.10 | 0.00-0.26 |
| TE | 0.45 | 0.26-0.63 |

The market reads running back touchdowns better; v2 reads receivers better.

Held-out results against v2 alone (development evidence, not prospective):

- log loss -0.0053 (-0.0099, -0.0012);
- the same rates fed into fantasy points (Warriors scoring): MAE -0.020
  (-0.034, -0.005) per player-game.

Also tried, not better: a single weight for all positions (-0.0041, CI
touching zero), v2 recalibrated alone (-0.0001), a geometric blend (-0.0036).

## Prospective record

Every hour the task freezes, create-only, each player whose game kicks off
within 3 hours (`td-scorer/forecasts/{game}_{player}.json`), so forecasts are
1-3 hours pregame. Grading joins this app's final stats; a TD counts rushing,
receiving, fumble recovery or special teams, and a player with no stat line
is void, as the bet is. The report (`_report.json`) gives the blend, v2 and
market log loss and the blend-minus-v2 CI by game.

## What would change serving

v2's touchdown inputs stay as they are. If the prospective record over at
least 4 weeks keeps the blend ahead of v2 (CI below zero), the next step is a
v2 version that takes its TD rates from this recipe, with its own
prospective record, and the owner's approval before decisions use it.

EdgeBot: `/td`, and a Sunday 10:45 CT post.
