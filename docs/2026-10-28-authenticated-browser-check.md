# Authenticated public browser check

Follow-up: the software repairs and post-deployment public-browser checks are
recorded in [browser repairs](2026-10-28-browser-repairs.md). The observations
below describe the pre-repair state and are retained as the original audit.

Checked the user's logged-in in-app browser at sports.camptwright.com on
October 28, evening Central time. This supplements the deployment origin tests;
it is not a claim that all models or transactions are qualified.

## Verified in the browser

- Public login and rendered Today, Fantasy overview, Waivers, Trade analyzer,
  NFL/NBA Props, Research, and Settings. No application-error page appeared.
- Settings showed 3/3 usable fantasy snapshots, current frozen capture and
  queue observations, and zero latest monitoring alerts.
- Waivers rendered two-week alternatives, a 1.0-point minimum gain, claim
  timing, cross-position warnings, and protected IR players.
- Trade package controls rendered corroborated roster choices and bounded
  player search. No trade was submitted or personal decision recorded.
- Research correctly separated the owner override from qualification, labeled
  the reconstructed blend retrospective, and displayed prospective week gates.
- The current NFL and NBA boards showed zero upcoming props; their historical
  trackers remained visible. This browser observation alone does not establish
  whether quote ingestion is complete or whether all games have begun.

## Remaining findings

1. Client navigation intermittently stalled. Settings → Fantasy, Waivers →
   Trade analyzer, and NBA Props → Research left the previous view rendered
   after inspection and an additional wait. Directly opening the same visible
   destination URL loaded the intended page. Other transitions worked. Root
   cause is not established; investigate client transitions/prefetch/refresh
   and public request handling before attributing this to database latency.
2. The 2016 Warriors matchup had an unfilled defense slot, with the probability
   withheld and an internal-looking `0: unknown player` blocker. The UI also
   showed empty pregame totals and Engine offense 0/0. Preserve the gate, but
   explain the missing slot clearly and investigate offensive total coverage.
3. Trade finder reported incomplete coverage. The package builder was present;
   automatic discovery is not fully available for that league.
4. The roster outlook still labels K/DEF as not modeled, and one IR quarterback
   has no engine research. These remain visible coverage gaps.
5. Odds API remaining was shown as 12 with an explicitly dated September 13
   observation. It must not be interpreted as a confirmed current balance.
6. The prop tracker uses CLV wording while its visible explanation describes a
   no-vig consensus close. Verify the rule/price basis before presenting those
   figures as verified book-specific CLV.

No lineups, roster transactions, bets, permissions, or security policies were
changed during this check.
