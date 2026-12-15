# Decision projections move toward engine v2 (2026-12-15)

Owner decision 2026-12-15: "move toward v2". Decision projections were
0.5 provider + 0.5 v2 for every position since 2026-10-15. Now, by position:

| Position | v2 weight |
|---|---|
| QB | 0.75 |
| WR | 0.75 |
| TE | 0.75 |
| RB | 0.50 (unchanged) |

`fantasy_decision_models.V2_WEIGHTS`; each blended player carries
`engine_v2_weight`, the served-decision capture records it, and the v2
prospective report's `production_blend` now grades these weights.

## Evidence (2026 weeks 6-14, frozen pregame forecasts, paired vs frozen Sleeper)

Starter pool = top N by either source's projection, never by outcome.

| v2 weight | Starter pool vs Sleeper (95% CI) | All players vs Sleeper |
|---|---|---|
| 0.5 (old) | -0.094 (-0.133, -0.058) | -0.029 (-0.064, +0.006) |
| 0.75 everywhere | -0.098 (-0.189, -0.011) | -0.014 |
| 1.0 (v2 alone) | -0.090 (-0.218, +0.032) | +0.022 |
| **QB/WR/TE 0.75, RB 0.5** | **-0.117 (-0.183, -0.059)** | **-0.029 (-0.074, +0.015)** |

Against the old 50/50 directly: starter pool -0.024 (-0.052, 0.000), all
players 0.000. RB got worse with more v2 at every weight, so RB stays at 0.5.

Caveat: the weights were chosen on these same weeks, so the gain is in-sample
and probably overstated. The expanding-window per-position fit in the same
report (weights fitted on earlier weeks only) did not beat 0.5 on all players
(+0.013, CI -0.027, +0.049). The served-decision capture builds the
prospective record for the new weights from week 15; if it turns negative
against 0.5, revert.
