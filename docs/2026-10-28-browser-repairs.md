# Repairs from authenticated browser verification

These changes address the October 28 public-browser findings. They preserve
the serving forecast math, owner override, probability gates, and missing-value
rules. No lineup, trade, waiver, bet, or model promotion is submitted.

## Changes

- Client links cancel delayed focus/hover prefetch on click. A single shared
  navigation guard suppresses automatic snapshot refresh while navigation is
  pending and falls back to the exact same-origin document destination after
  five seconds if the client transition has not committed. New clicks replace
  old deadlines; completed transitions cancel them. This is bounded recovery,
  not a claim that every upstream cause of a stalled React transition is known.
- Matchup provider and offensive-engine subtotals are assembled server-side
  from the source checkpoint. They no longer depend on sending the entire
  comparison catalog to the browser. Coverage counts explicitly distinguish
  a subtotal from a complete team forecast.
- Empty platform slots are identified by position instead of `0: unknown
  player`. The card can show unstarted, available, position-compatible bench
  alternatives with corroborated roster ownership, excluding reserve players
  and availability holds. The owner must still select a starter on the fantasy
  platform. Incomplete lineups continue to withhold win probabilities.
- Trade discovery compares a fixed covered prefix of the remaining weeks when
  the first missing projections belong to exact scheduled games whose kickoff
  is unannounced. The displayed requested/evaluated/excluded weeks make the
  limitation explicit. Ordinary missing projections still block, incomplete
  partner rosters remain excluded, and never-drop preferences are respected.
  It is a partial-horizon lineup comparison, not full-season trade value.
- Existing league-scored K/DST specialist research is wired to the roster and
  outlook tables. It uses its original constant-role per-game estimate and
  conditional ROS total. Known fixtures with unknown kickoff times retain
  unknown times; duplicate or inconsistent schedule bindings withhold weekly
  rows. Amber labels distinguish this unpromoted research from the engine.
- Old or invalid quota observations show an unknown current balance while
  retaining the dated last report. Consensus closing-price comparisons are
  labelled proxies, not verified book-specific CLV or settled profit.

## Verification before deployment

- Backend: 1,224 passed, one skipped, twenty intentionally deselected, using
  the dedicated disposable PostgreSQL test database.
- Frontend: 74 tests passed; TypeScript, lint, and production build passed.
- New tests cover stalled/committed/replaced navigations, null versus zero,
  aggregate coverage without a catalog, empty-slot bench eligibility, missing
  kickoff trade horizons versus genuine missing history, never-drop, and
  specialist schedules with unknown times and conflicting weeks.
- A read-only live trade benchmark took 0.856 seconds and found ten mutual
  comparisons across weeks 8–15; weeks 16–18 remained explicitly excluded.
- With the deployed runtime dependency versions, prediction identity remains
  `82cae8d4e97a29c460dc9b3385e3fbcd03b2d56aebdb04a096f8e114f0515b26`
  and capture cohort remains
  `173703912f64fc76d8d4ef77f514d5831b15bef42aa1fa468c6bab031c4cca52`.

## Live deployment and authenticated browser verification

Deployed October 28, evening Central time (server evidence is timestamped
October 29 UTC). All eight backend services match release
`21c219669b230f005596058f25bafa500308792a8e0ae133a6ef3854d15a5381`.
Production dashboard build `SC7i-LX25O_2hsXfzWm8t` matches all 103 source files
and 143 sealed build artifacts. No new migration was needed; database revision
remains `0032_evidence_query_indexes`.

Verified using the user's logged-in public in-app browser after reloading the
deployed UI:

- Settings → Fantasy, Overview → Waivers, Waivers → Trade analyzer,
  Trade → Overview, Props → NBA → Research, and Research → Settings completed
  through ordinary clicks. The previously stalled transitions no longer needed
  a manual destination load in these checks. The timeout recovery remains as
  protection against later stalls; no browser security or Access policy changed.
- The matchup displayed 7/7 engine offense coverage on both sides and an 8/9
  provider subtotal, replacing the misleading 0/0 display. The empty DEF slot
  was named explicitly, with Cincinnati Bengals (8.74 current provider points)
  offered as an unstarted owned bench option. Nothing was selected on Sleeper.
- Trade discovery displayed ten mutual comparisons (eight shown), consistently
  compared weeks 8–15, and disclosed excluded weeks 16–18 plus the withheld
  incomplete partner roster.
- K/DST research schedules are attached for two specialists in each of all
  three leagues. The public roster outlook displayed Aubrey's seven observed
  games and separately labelled conditional weekly/ROS history research.
- Settings displayed the stale quota balance as Unknown with its dated last
  observation; the props page displayed consensus-close proxy wording and the
  explicit unverified-CLV disclaimer.
- All three leagues returned current snapshots after repeated publication
  cycles. A brief source invalidation during ingestion was shown as unavailable
  and recovered through normal publication and browser retry; no stale data was
  relabelled current. This is observed recovery, not a continuous-uptime claim.
- The deployed prediction identity and prospective cohort match their pre-fix
  values. Prospective qualification and verified financial settlement remain
  separate requirements; these presentation repairs do not satisfy them.

The actual empty platform lineup slot still requires an owner selection on
Sleeper. Unknown future kickoff times remain unknown. Specialist history is
visible research, not a newly validated or promoted K/DST model.
