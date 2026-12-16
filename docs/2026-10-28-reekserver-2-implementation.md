# Reekserver-2 reliability, performance, and personal tools

Starting source: clean `2d65e4e`. Implements the October 27 audit without changing NFL serving weights or treating unobserved future outcomes as qualification.

## Workstream plan

1. **Coverage agent:** dedicated freshness/publication and presentation queues; bounded coalescing; task lag and useful-data readiness; validated performance indexes and safe incremental evidence processing.
2. **Root:** immutable-release fingerprint caching, tool-specific readers, independent panel fetch/streaming, operations UI, generated current-state document, integration/deployment verification.
3. **Model agent:** chronological served-blend evaluation/override provenance; official NBA availability and minutes scenarios; version-bound captures and correction-aware real-line grading.
4. **Availability/personal agent:** generation-bound personal change brief, frozen alternatives and decision-impact reporting, intent-prefetched client navigation.

## Acceptance

- Valid fantasy publication continues while heavy historical jobs run; redundant refreshes coalesce, immutable captures/corrections are not discarded.
- Source/model identity and validity checks remain authoritative; ordinary reads do not repeatedly parse the same immutable source trees.
- Tools assemble only required data and never mix snapshots between primary/secondary evidence.
- Real PostgreSQL accepts the migration; query plans and measured full-data responses improve, not only updating placeholders.
- Observations report queue wait, valid snapshot counts, quote/provider coverage, capture/grading freshness, and served identity without leaking credentials.
- Model weighting experiments use only earlier weeks; immutable final blend evidence is graded separately by league/provider. Existing research/override history remains visible.
- NBA report timestamps, unavailable/not-submitted/conflicting statuses, artifact versions, exact prices/rules, voids/pushes, missing results and corrections are retained distinctly.
- Personal changes reference dated observations; decision impact uses alternatives actually frozen before kickoff, not hindsight-invented counterfactuals.
- One generated current-state document reconciles source/release, serving/qualification, sources and deployment host; historical documents are retained.
- All suites use the dedicated disposable test database. No test decisions or model promotions are written to production.

## Production cutover verification — October 28

Production and loopback preview are switched on reekserver-2. Final backend
release `bb16f308ff574ce7f201f5e2c9c588202721c7da4bba0b25db4e6ca93730f08e`
matches all eight backend services (371 source files and pinned dependencies).
The production dashboard matches all 102 reviewed UI source files and 142 sealed
Next artifacts; build ID `vszjMbS-enV0CHM_hbgpO`.

- Paused scheduler/worker writers for the PostgreSQL restart. Enabled
  `pg_stat_statements` without changing memory settings or removing volumes.
- Migration `0032_evidence_query_indexes` applied successfully to production;
  all five indexes are valid. A latest typed-archive query used the new index
  with a 0.114 ms execution, and a representative game-stat read used the
  game-leading index with a 4.002 ms execution. These are individual samples,
  not workload-wide latency guarantees.
- All three configured fantasy leagues remained usable across repeated
  publication cycles. Publication took approximately 22–24 seconds per complete
  cycle; observed admission waits were 2–8 ms. Presentation jobs completed in
  approximately 0.25–0.30 seconds. No snapshot TTL was extended.
- Twenty-seven authenticated full-data reads across three leagues and three
  tools returned current snapshots. Observed request times were 128–236 ms.
  Overview payloads were 54–76 KB, trade 236–309 KB, waivers 313–405 KB. These
  are small warm samples, not a p95 benchmark or continuous uptime claim.
- Deployed Today, waiver, trade, NBA props, research, and Settings pages returned
  HTTP 200 through loopback preview with no application-error or streamed-error
  digest. Production dashboard source/build identity was independently checked.
- Fixed a live integration issue: NBA's report-index page returned HTTP 403,
  while the public timestamped PDFs remained accessible. The collector now
  falls back to at most five recent public PDF URLs, stops on a denied PDF,
  and retains the same header/time/content checks. Three discovery regressions
  passed. The 17:45 ET report was archived with 22 bound rows and nine unresolved
  rows; unknown availability remains unknown. The refreshed NBA board contained
  840 rows, 832 engine estimates, and 340 frozen research records.
- Normal production queues initialized the new capture, grading, official-report,
  and monitoring jobs. Research reports are current; future outcome evidence is
  still required. No serving weights or promotion gates were changed.
- Preflight verification: 1,215 backend tests passed (one skipped, twenty
  intentionally deselected), 69 frontend tests passed, TypeScript/lint and
  production build passed. Targeted discovery/evidence checks passed after the
  live NBA fix. No test records were written to production.

The external scripted check was blocked at Cloudflare with error 1010. An
authenticated public-browser session was therefore not verified; Access/WAF
settings were left intact. Origin health, production source identity, loopback
page rendering, data readiness, and scheduled publication were verified.

The generated [current-state observation](CURRENT_STATE.md) records the final
release, migration, serving identity, qualification, and dated monitoring data.
Source changes are deployed but remain uncommitted; no commit or push was part
of this cutover request.
