# Full-app audit and repair — November 1, 2026 (Central)

This is a source, test, dependency, runtime, API and authenticated-browser audit. Measurements after midnight UTC are still November 1 in Chicago. It is not a guarantee that every possible defect has been eliminated or that the prediction models are qualified.

## Repairs implemented

1. **Production security dependencies.** Next.js and its ESLint config move from 15.5.24 to 15.5.28, Sharp to 0.35.5, and source-map-js to its patched release. The Python runtime lock moves Certifi from 2026.7.22 to 2026.10.19. Compatible build-tool updates and a version-scoped brace-expansion 1.1.21 override remove the high-severity build-tool finding. Production npm and pinned Python scans return no known vulnerabilities. This is package-advisory coverage, not a complete OS/image penetration test.
2. **Monitoring history amplification.** Every five-minute runtime observation previously retained a complete publication ring, inside another 288-observation ring. Production stored 21,876,499 decoded JSON bytes. The observer had 254 recorded restarts and reached its 192 MiB cap; cgroup evidence did not prove OOM kills. Historical observations now retain aggregates and the latest observation retains eight recent executions and bounded job detail. Existing rows compact on write, preserve their original timestamps and digest validation, and do not change forecast archives. One measured post-repair payload was 656,000 bytes (about 97% smaller).
3. **Ingestion memory accumulation.** Two long-lived worker children used approximately 1,105,244 and 433,208 KiB RSS, close to the shared 1.5 GiB container cap. The ingestion worker now recycles after 100 tasks or a completed task exceeding 512,000 KiB RSS. This is post-task recycling, not a mid-task kill or a guarantee against an oversized individual task. Evaluation already recycles separately. The database and queue contents were retained.
4. **Odds API balance bootstrap.** The NFL collector checked a stale September balance of 12 before making any request. It could continually renew its own guard even after an actual provider reset. Within the existing season, kickoff window, serialized lock and interval reservation, a stale/missing balance now permits only the zero-credit events request. Fresh successful headers must establish sufficient remaining credits before paid odds are requested; missing headers, low balance, 429, and cooldowns remain blocking. No calendar-based reset or fake balance is inferred. The next real pregame window, not an out-of-window paid call, is the live collector test.
5. **Current incident labels.** Rolling route samples remain available, but a route with no requests in the last 15 minutes no longer creates a current slow/error incident from days-old samples. Process-change alerts still explicitly include planned deployments.
6. **Scheduled active-slate authentication.** The scheduled validator omitted the private API credential. All API probes therefore failed before examining data. The validator now sends the credential only to the configured API origin; dashboard credentials are never copied from it. It records HTTP status codes and marks protected/redirected dashboard pages as requiring browser verification, rather than passing them or confusing authentication with empty coverage. Empty eligible offers still do not establish slate coverage.
7. **Accurate UI explanations.** The matchup explanation now describes the implemented final-points-plus-unstarted-projections simulation instead of contradicting it with a pregame-only statement. In-progress starters still withhold simulation. Empty prop/parlay feeds now mention collection windows, quotas and verification instead of claiming books have not posted prices.

## Coverage and findings by subsystem

| Area | Evidence reviewed | Outcome / practical limit |
| --- | --- | --- |
| Release and services | Root instructions, Compose topology, sealed backend sources and pinned packages across six production and two preview services; both frontend artifact manifests | Rebuilt and reconciled releases. No database restart or queue purge. Existing unrelated work preserved. |
| Authentication | FastAPI router dependencies, constant-time token validation, dashboard Cloudflare JWT middleware, loopback preview boundary, server-only proxy credentials | Boundaries retained. Public session initially expired; owner signed in and authenticated verification resumed. |
| Providers and ingestion | Season/quota pacing, price-pair/event/player binding, collector schedules, correction/completeness status APIs | Quota bootstrap repaired. Other Odds API sports remain paused under the existing NFL-priority policy. External quota/availability limits are not bypassed. |
| Results and correction evidence | Result repair/completeness endpoints, archived grades, prospective reports, PostgreSQL revision | Endpoints respond. Missing, conflicting and historical results remain withheld rather than inferred as zero. Week 8 is not a fully completed week during this Sunday-night audit. |
| Fantasy tools | All nine tool-specific views, all three configured leagues, roster/availability, late swap, multiweek waiver and trade safeguards, source-bound background summaries | Three usable league checkpoints observed. Missing engine coverage remains distinct from bye/confirmed absence; protected drops and legal roster constraints retained. |
| Fantasy outcomes | Final-result handling, started-game withholding, empirical dispersion/correlation model and UI output | Research simulation, not a promoted probability. Current model qualifications still need additional independent graded weeks. |
| Waivers and trades | Public UI, selected horizon blockers, market-value context, bounded player catalog, background trade summary | Sunday completed-player coverage can block the current-week comparison. A separate explicit next-week planning view would be useful; do not zero completed/missing projections to force recommendations. |
| Props and markets | Current eligible quotes, identity gates, best-bets empty state, soft/sharp book comparison, research labels, market UI | No actionable props observed. Large team-model edges remain research with missing version-bound validation. API success is not proof of a usable offer. |
| Parlay builder | Local parsing endpoint and UI, single-book constraints, research/consensus pricing, same-game display regression coverage | No fake eligible legs were manufactured or wagers placed. Empty-board explanation corrected. |
| Ledger and receipts | Bounded reads, typed requests, preview/commit hashes, idempotency, exact receipt/placement matching and transaction lock | Receipt imports remain explicit, without OCR guessing. Consensus closing observations remain proxies until book/rule-specific evidence exists. |
| Research/model promotion | Current prediction/cohort identity, served-decision evidence, NBA result reports, version-bound gates | No model promotion performed. Some NBA prop model Brier scores remain worse than their market comparison; accumulating data is not itself a reason to promote. |
| Frontend delivery | Build/type/lint checks, all component regressions, real authenticated navigation and partial-data states | Compact tool views retained; overview no longer requires the former full megabyte response. Catalog-heavy tools can still be reduced further. |
| Monitoring and storage | Checkpoint JSON sizes, cgroup pressure counters, process RSS, worker command, observer restart count, disk headroom | Compaction and recycling deployed. No global storage exhaustion observed. Longer operational observation is still needed beyond point-in-time checks. |

## Performance observations

Single internal post-deployment samples, not a load-test p95 or internet/browser navigation timing:

| Fantasy view | Response bytes | API duration (ms) |
| --- | ---: | ---: |
| Overview | 58,752 | 174 |
| Team | 61,250 | 130 |
| Start/Sit | 54,482 | 131 |
| Waivers | 308,423 | 231 |
| Players | 240,190 | 146 |
| Trade | 232,722 | 148 |
| League | 234,684 | 149 |
| Recap shell | 490 | 98 |
| Decision journal | 311,334 | 172 |

Standings and trade summaries returned in 116 and 114 ms in the same check. These samples include cold/warm differences and do not establish a stable performance percentile. Large catalog/journal/waiver payloads remain worthwhile future optimization targets; remove fields only with consumer coverage tests.

## Verification

- Backend baseline: 1,224 passed; one skipped; 20 deliberately deselected. Expanded suite results are recorded in the final verification below.
- Frontend baseline: 74 passed; new matchup rendering regression expands this to 75.
- Production dependency advisory scans: zero known vulnerabilities in the patched production npm tree and pinned Python lockfile.
- Python static undefined-name/export/local-binding checks across src, config and scripts: passed.
- Frontend TypeScript, lint and optimized build: passed.
- Real PostgreSQL test database is isolated on local port 5433; production data was not truncated or used as the test fixture.
- Existing schema stays at 0032_evidence_query_indexes; this repair adds no migration.

## Remaining limitations and next improvements

- Eighteen moderate npm advisory nodes remain in development-only ESLint/minimatch dependencies. The suggested automatic force fix downgrades ESLint across incompatible major versions. Do not globally force minimatch 11 into consumers using older export contracts; migrate the lint toolchain deliberately with lint/type/build validation. No high or critical production or build-tool advisory remains in the final package scan.
- NFL paid collector recovery must be observed in its next configured pregame window. Fresh provider headers, not the passing offline test or calendar date, establish the actual balance.
- Current qualification is below the required independent weeks (for example engine v1 4/6, depth 3/5 in the generated observation). Owner override and qualification remain separate. Period/scorer settlement and specialist/prospective gaps still require actual evidence.
- Improve future-week waiver planning and freeze/read completed-player projection context separately from actionable pregame forecasts. The current conservative withholding is preferable to treating missing projections as zero.
- Continue monitoring observer stability and per-task worker memory. Recycling contains retained allocations; a single task approaching its cap should be profiled and batched.

## Sources

- [Next.js image optimization advisory](https://github.com/advisories/GHSA-2464-fhr4-w9xw)
- [Next.js server-action resource exhaustion advisory](https://github.com/advisories/GHSA-p3m5-59mp-jv5r)
- [Certifi trust-store advisory](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2)
- [Odds API events and usage documentation](https://the-odds-api.com/liveapi/guides/v4/)

## Final release verification

- Backend: **1,232 passed**, one skipped, 20 deliberately deselected; isolated PostgreSQL suite completed in 52.77 seconds.
- Frontend: **75 passed**; type checking, lint and optimized build passed after the final copy changes.
- All eight backend services match release `00f7da320b02eab79dd6d019850853ec7daaaf07357c23652aeaa51ff9f28e08` and the pinned package inventory.
- Production and preview dashboards both match sealed build `Sutb0xNz88sF9toZVv4LM`, with 143 artifacts checked in each.
- Corrected scheduled validation was actually executed on the server: `partial_browser_verification_required`; its API probes no longer fail authentication. This is intentionally not a fully passed slate-coverage claim.
- Three consecutive pre-final-recreation observer samples succeeded at 03:54, 03:59 and 04:04 UTC, with zero restarts on that repaired container and approximately 79–85 MiB RSS. The final matching-source recreation starts a new observation interval; this does not establish long-term reliability.
- Public authenticated browser checks covered Settings, Fantasy overview, waiver planning, player catalog, trade analysis, Props/parlay presentation, Markets and Research. All nine fantasy tool API responses were successful. No platform transaction, receipt, wager or personal decision was manufactured for testing.
- Prediction version and capture cohort remain those recorded in `CURRENT_STATE.md`; no serving promotion was performed.
- A later browser sample showed 2/3 usable checkpoints during updates, while subsequent API sampling returned 3/3. Snapshot availability is intermittent around revision changes; this audit does not claim continuous 3/3 service. The expired/revision-mismatched checkpoint is withheld rather than served as current. Measure the unavailable interval and publication/source revision timing before changing that correctness gate.
- The authenticated Experiments page also loaded the NFL team and player-stat labs after deployment.

## Snapshot availability follow-up

The timestamp-only invalidation cause now has a tested and deployed correction. See [the migration, UI refresh and real-provider verification](2026-11-01-snapshot-heartbeats.md). Genuine payload changes still invalidate; unchanged refreshes no longer needlessly discard usable forecasts. This supersedes the earlier heartbeat-specific availability gap, without asserting uninterrupted uptime or relaxing evidence gates.

## November 2 follow-up

[Next-week waiver planning and provider validation](2026-11-02-next-week-waivers.md) are now implemented and deployed. Future horizons reuse saved projections in the background; never-drop choices are checked again at display time. The zero-credit Odds API balance probe recovered the account's fresh 500-credit telemetry in the real scheduled window. Matching paid pregame prop offers remains unverified.
