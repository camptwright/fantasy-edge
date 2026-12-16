# Next-week waiver planning — November 2, 2026 (Central)

## Implemented

Waiver planning now offers explicit **This week / Next week** controls, combined with the existing two-, three- and four-week horizons. Next-week planning uses the next fantasy week in the saved checkpoint; it does not silently change the selected league's week or substitute completed scores for forecasts.

The existing background presentation worker computes the future plans from the checkpoint's existing weekly engine evidence. GET requests only read source-generation-bound, recipe-bound and expiry-bound summaries. Missing or outdated summaries show an updating state and retry; there is no heavy solver fallback in the page request. No prediction or capture identity changed, and no model was promoted.

Coverage stays strict: missing future projections withhold a comparison; only verified byes and confirmed absence are zero. IR/taxi players remain protected. Kicker/defense streaming requires a provider projection explicitly bound to the selected future week; current-week or unbound specialist points cannot be reused. Planning stops at the regular-season boundary.

The compact waiver reader also rechecks the current never-drop list before displaying cached drops or alternative drops. A newly protected player is suppressed immediately, without waiting for the next model refresh. FAAB pacing and specialist labels use the selected planning week.

## Verification

- Backend: **1,246 passed**, one skipped, 20 deliberately deselected.
- Frontend: **78 passed**; TypeScript, lint, generated schema check and optimized build passed.
- Tests exercise future-only projection coverage, missing values, protected drops, season boundary, selected-week specialist projections, GET-without-solver behavior, immediate never-drop enforcement and URL/selection preservation.
- Test isolation now clears `fantasy_never_drop` in the isolated PostgreSQL fixture, preventing persisted owner preferences from contaminating later test runs. Production data is not used for fixture resets.
- All eight backend services match release `32c0560df8f1a857c77847102c7c287e416f1e39e0a0fb74151402667d9dfb14`.
- Both dashboards match sealed build `fx6pV37aFVUT2FSI4ohki` (143 artifacts each).
- Schema remains `0034_future_heartbeat_guard`; no migration was needed for this feature.
- The live Crossover league produced two future research moves for each tested horizon, starting Week 10 from its Week 9 checkpoint. The other Sleeper league produced no positive future moves after its summary completed. ESPN comparisons remain withheld for missing future-week coverage. These are outcomes of the existing research engine, not qualified recommendations or submitted claims.
- Sampled warm next-week API requests were roughly 170–370 ms. Recent background presentation jobs completed in approximately 0.25–0.97 seconds, including the added future planning. These are point-in-time samples, not load-test percentiles.
- The public browser briefly received a 502 during dashboard recreation, then recovered after startup. This rollout does not provide zero-downtime deployment.

## Provider follow-up

The earlier Odds API stale-balance repair has now run in the real scheduled pregame window. Stored telemetry observed a successful zero-credit response at **November 2, 7:13 PM CT**, with 500 remaining, zero used, and the quota guard cleared. Three stored collector runs still reported no matching pregame event within the horizon and wrote no prop rows. Balance recovery is verified; paid offer/event matching is not. No out-of-window paid call or quota override was made.

Development-only lint dependency advisories and remaining prospective model qualification still require their separate follow-up. This change does not relax those gates.

Authenticated browser verification: This week displayed Week 9; selecting Next week displayed Week 10. A briefly pending summary resolved through automatic retry without a reload and showed the Crossover league's two future research moves. The deployed dashboard's 103 source files exactly match the tested local source inventory. Future projections remain conditional research, including role/participation uncertainty; this feature does not independently validate those assumptions.
