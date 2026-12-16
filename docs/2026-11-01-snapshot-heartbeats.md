# Snapshot availability follow-up — November 1, 2026 (Central)

## Implemented and deployed

Routine source refreshes previously invalidated fantasy checkpoints even when only `synced_at` changed. The live pre-repair comparison showed the two Sleeper leagues' bound revisions behind the current league revisions by 22 and 21 respectively. Those counters alone do not prove every individual changed row was a heartbeat; real payload changes remain relevant.

Migration `0033_fantasy_heartbeats` changes only the source invalidation trigger's UPDATE comparison for leagues, rosters and league snapshots. It ignores a forward fetch timestamp when the remaining row is identical. ESPN league timestamps retain full invalidation because the reader also uses them to bind provider defense identities. Unknown league platforms stay conservative. Inserts, deletes, truncation, changed scoring/rosters/projections, and backdated timestamps keep invalidating the relevant scopes.

Migration `0034_future_heartbeat_guard` explicitly invalidates future-dated timestamps as well. It uses the database's wall clock rather than transaction-start time, so legitimate fetches made after the transaction began are not mistaken for future timestamps.

Neither migration extends a checkpoint's original expiry, edits its payload/digest, serves an already-invalid checkpoint, changes model calculations, or promotes a model. Readers continue enforcing recipe, digest, source scope, time and evidence checks.

Open Settings, Props and Markets workspaces now refresh once per minute through the existing visibility/navigation-safe component. Research refreshes every five minutes. Hidden tabs do not poll, and background refreshes defer during intentional navigation. This prevents a long-open page from indefinitely labelling an old render as current. Refreshing these views reads existing data; it does not invoke paid provider collection.

## Verification

- Both migration upgrades and downgrades were executed against the isolated real PostgreSQL test database.
- Complete backend suite: **1,241 passed**, one skipped, 20 deliberately deselected.
- Complete frontend suite: **76 passed**; TypeScript, lint and optimized build passed.
- Regression cases cover unchanged expiry, forward heartbeat reuse, backdated/future timestamps, actual content changes, ESPN identity timestamps, and all pre-existing scoped invalidation/concurrent transaction checks.
- Production PostgreSQL applied both migrations and is at `0034_future_heartbeat_guard`.
- All eight backend services match sealed release `66f7ce85c0649c717f86b519e8f4d98281db89b395927e04c59e5302dfc76156`.

Two genuine free-provider refreshes were run; no synthetic roster data or quota override was used:

1. The first refresh had unchanged league and roster content but genuinely changed snapshot content. Each Sleeper league revision advanced once, and the affected checkpoints were correctly withheld until rebuilt.
2. The second refresh had identical league, roster and snapshot content. All three fetch timestamps advanced for both Sleeper leagues. Their revisions stayed at **54319** and **53200**, and usability stayed **3/3 before and after** the refresh.

These are bounded live checks, not an uptime guarantee. Actual source changes and expired evidence can still cause a short rebuilding state. Removing that correctness gate would be unsafe.

## Still open

The production dependency scans remain clear from the preceding audit. Development-only lint/minimatch advisory nodes require a deliberate compatible toolchain migration; no forced major-version override was introduced here. Odds API balance recovery still needs observation during its configured pregame window. Model qualification continues to require independent prospective outcomes; no evidence gates were relaxed.

Production and preview dashboards both match sealed build `zl7ec4uqab5A8WRJn14Sa` (143 artifacts verified each). The post-cutover observer used approximately 79 MiB of its 192 MiB limit; ingestion used approximately 146 MiB at that sample. These are point-in-time measurements. Current prediction/cohort identities are unchanged in the regenerated `CURRENT_STATE.md`.

Authenticated-browser verification: the open health page's “Checked” timestamp advanced from 10:28 to 10:29 PM CT without a reload or navigation. The deployed UI's 103 source files exactly match the tested local inventory (no missing, unexpected or changed files). The observer then completed another five-minute cycle with zero restarts; its history stayed bounded at 655,540 decoded bytes.

A subsequent scheduled sync at about 10:30 PM CT advanced the two Sleeper revisions once each (rather than the earlier 21–22 advances). Its changed payloads still caused a temporary rebuilding state, as intended. The following checkpoints were rebuilt at 04:30:21/30/37 UTC and bound to all current revisions. Timestamp-only reuse does not remove availability gaps caused by genuine new inputs.
