# Serving publication and query operations

The `freshness` worker consumes only replaceable fantasy checkpoint publication.
The `presentation` worker calculates optional saved standings/trade summaries.
Neither shares a worker with model grading, compression, retention research, or
specialist research. Both use prefetch one and single concurrency. Captures and
result corrections retain their existing durable, unexpired delivery.

Publication admission uses a Redis ownership token, coalescing queued/running
work per task and league. Pending leases last 65 seconds; admitted messages
expire after 55 seconds. Starting work renews its lease to 150 seconds, exceeding
the 120-second hard limit. Compare-token release cannot remove another worker's
lease. A killed worker recovers through bounded lease expiry. No snapshot TTL
or game-lock rule was extended.

`publication_admission.readiness(db)` verifies the same source-bound checkpoint
reader used by the app. Its current per-league ratio is an observation, not
continuous uptime. `metrics_snapshot(redis)` returns bounded enqueue/start wait,
execution duration, completion state, current pending ages and coalescing counts.
Runtime and operations histories persist observations across API restarts;
operations alerts include unavailable fantasy snapshots independently of HTTP
health. Immutable forecast/result evidence is never copied into queue metrics.

## Deployment and verification

Build and start `freshness` and `presentation` alongside the normal API/worker/
evaluation fleet. Drain or expire old replaceable refresh messages on the
evaluation queue naturally; do not purge queues containing captures or results.
Check that fresh workers consume their named queues and that ordinary worker
startup does not dispatch historical evaluation. Only the evaluation consumer
requests startup catch-up, admitted once per two minutes through Redis.

Observe all configured leagues throughout a complete research/compression
cycle. Report full-data validity and publication wait/duration; an HTTP 200
placeholder is not a successful fantasy read. Check the last publication for
each league and the source/model version as well as worker process health.

## PostgreSQL changes

Migration `0032_evidence_query_indexes` builds five indexes concurrently:
typed archive/date lookup, game-leading player statistics, exact shadow entry/
close identity, and league/date personal decisions. It preserves immutable JSON
payloads and the player/game/stat uniqueness constraint. A real PostgreSQL
migration and representative `EXPLAIN (ANALYZE, BUFFERS)` checks remain required
for deployment acceptance; source compilation cannot establish query benefit.

Shadow closing now excludes already closed immutable observations in SQL before
payload expansion. Every unresolved entry remains eligible on each pass, so a
late quote or changed game remains retryable. This is a narrow incremental
improvement, not a claim that all historical graders have been converted.

The Reekserver-2 compose override preloads `pg_stat_statements`. Applying that
command requires a deliberate PostgreSQL restart; deploying only app services
does not activate it. After the planned restart, run as the database owner:

```sql
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SELECT queryid, calls, total_exec_time, mean_exec_time, rows
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
```

Treat query text as private; prefer query IDs and aggregates in dashboards. No
shared-buffer/work-memory tuning is applied. Any later benchmark must budget
against PostgreSQL's 2 GiB container limit and concurrent queries.
