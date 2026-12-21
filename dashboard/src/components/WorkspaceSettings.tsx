import { fantasyApi } from "@/lib/fantasy-api";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ChevronRight } from "lucide-react"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"

type Operations = { status: string; alerts: string[]; latest?: { at: string; performance: { peak_rss_bytes?: number } } };
type Odds = { configured?: boolean; quota_blocked?: boolean; quota_floor?: number; telemetry?: { remaining?: number | null; used?: number | null; observed_at?: string };
  sports?: { sport: string; reason: string; window_opens_at?: string | null }[] };
type Props = { enabled?: boolean; providers?: Record<string, { configured: boolean; daily_limit: number; reserved_today: number; unit: string; blocked_seconds: number }> };
type Publication = { task?: string; scope?: string; outcome?: string; state?: string; completed_at?: string;
  wait_seconds?: number | null; runtime_seconds?: number | null; coalesced?: number | string };
type UsefulData = {
  sampled_at?: string;
  fantasy?: {status: string; valid_leagues?: number; configured_leagues?: number; valid_ratio?: number | null;
    leagues?: {league_id: string; valid: boolean; last_generated_at?: string | null; expires_at?: string | null; recipe_version?: string | null}[]};
  forecast_capture?: {status: string; age_seconds?: number | null; stale?: boolean; captured_at?: string | null};
  queue_observation?: {status: string; observed_at?: string | null; age_seconds?: number | null; waiting?: Record<string, number | null> | null;
    publication?: {jobs?: Publication[] | null; events?: Publication[] | null; max_recent_wait_seconds?: number | null; oldest_queued_age_seconds?: number | null}};
  database?: {status: string; top_queries?: {query_id: string; calls: number; total_exec_ms: number; mean_exec_ms: number}[]};
  source_recipe_cache?: {hits?: number; misses?: number; entries?: number};
};

const label = (s: string) => s.replaceAll("_", " ");
const when = (iso?: string | null) => iso && Number.isFinite(new Date(iso).getTime()) ? new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" }) + " CT" : "not observed";
const known = (n?: number | null): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0;
const elapsed = (n?: number | null) => known(n) ? n < 60 ? `${n.toFixed(1)}s` : `${(n / 60).toFixed(1)}m` : "unknown";
const taskLabel = (task?: string) => task === "fantasy.refresh_fantasy_models" ? "Fantasy publication" : task === "fantasy.refresh_workspace_views" ? "Tool summaries" : "Publication job";

function Tile({ k, v, sub, tone = "" }: { k: string; v: string; sub: string; tone?: string }) {
  return <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"><dt className="text-xs text-slate-400">{k}</dt><dd className={`mt-1 text-xl font-semibold capitalize tabular-nums ${tone}`}>{v}</dd><dd className="mt-1 text-[11px] text-slate-500">{sub}</dd></div>;
}

/** Native health summary: service alerts and provider quotas. Opening it spends no provider credits. */
export async function WorkspaceSettings() {
  const [ops, odds, props, useful] = await Promise.all([fantasyApi<Operations>("/operations/history", 5000),
    fantasyApi<Odds>("/calibration/odds-status", 5000), fantasyApi<Props>("/calibration/prop-provider-status", 5000),
    fantasyApi<UsefulData>("/api/v2/operations/usefulness", 5000, {production: true})]);
  const fantasy = useful?.fantasy;
  const queues = useful?.queue_observation;
  const publication = queues?.publication;
  const quotaAge=odds?.telemetry?.observed_at ? (Date.now()-Date.parse(odds.telemetry.observed_at))/1000 : NaN;
  const quotaCurrent=Number.isFinite(quotaAge) && quotaAge>=0 && quotaAge<=86400;
  const validCount = known(fantasy?.valid_leagues) && known(fantasy?.configured_leagues)
    ? `${fantasy.valid_leagues} / ${fantasy.configured_leagues}` : "—";
  return <div className="space-y-8">
    <section aria-label="Useful forecast data">
      <div className="flex flex-wrap items-baseline justify-between gap-2"><h2 className="text-lg font-semibold">Usable fantasy data</h2><span className="text-xs text-slate-500">Checked {when(useful?.sampled_at)}</span></div>
      <dl className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile k="Valid league snapshots" v={validCount} sub={fantasy ? `Usable now · ${label(fantasy.status)} · sampled, not uptime` : "Snapshot validity unavailable"} tone={fantasy?.status === "ready" ? "text-emerald-300" : fantasy ? "text-amber-200" : ""} />
        <Tile k="Frozen forecast capture" v={useful?.forecast_capture ? label(useful.forecast_capture.status) : "—"} sub={`Age ${elapsed(useful?.forecast_capture?.age_seconds)} · ${when(useful?.forecast_capture?.captured_at)}`} tone={useful?.forecast_capture?.stale ? "text-amber-200" : ""} />
        <Tile k="Queue observation" v={queues ? label(queues.status) : "—"} sub={`Observed ${when(queues?.observed_at)} · age ${elapsed(queues?.age_seconds)}`} />
        <Tile k="Oldest queued publication" v={elapsed(publication?.oldest_queued_age_seconds)} sub="Dated observer sample; missing is unknown" />
      </dl>
      {!useful && <p role="status" className="mt-3 text-sm text-amber-200">Useful-data monitoring is unavailable. League validity, capture freshness, and queue lag are unknown.</p>}
      <Collapsible className="mt-4 rounded-xl border border-slate-800 p-4">
        <CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none cursor-pointer text-sm font-semibold"><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />Publication and queue details</CollapsibleTrigger><CollapsibleContent>
        <p className="mt-2 text-xs text-slate-500">A current observation describes when monitoring ran; it does not certify worker health. Queue counts exclude reserved and running jobs.</p>
        <p className="mt-2 text-xs text-slate-500">Observer: {queues ? label(queues.status) : "unknown"} · sampled {when(queues?.observed_at)}.</p>
        <dl className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">{["celery", "evaluation", "freshness", "presentation"].map(queue => <div key={queue}><dt className="text-xs capitalize text-slate-500">{queue === "celery" ? "Ingestion" : queue} waiting</dt><dd className="mt-1 tabular-nums">{known(queues?.waiting?.[queue]) ? queues?.waiting?.[queue] : "—"}</dd></div>)}</dl>
        <p className="mt-3 text-xs text-slate-500">Maximum recent publication wait: {elapsed(publication?.max_recent_wait_seconds)}. Based on retained executions in this observer sample.</p>
        {!!fantasy?.leagues?.length && <ul className="mt-4 space-y-2 text-xs">{fantasy.leagues.map(league => <li key={league.league_id} className="rounded-sm border border-slate-800 p-2">
          <p><a className="text-slate-300 hover:text-emerald-300" href={`/workspace?view=fantasy&league=${encodeURIComponent(league.league_id)}`}>League …{league.league_id.slice(-6)}</a><span className={league.valid ? "ml-2 text-emerald-300" : "ml-2 text-amber-200"}>{league.valid ? "Usable" : "Unavailable"}</span></p>
          <p className="mt-1 text-slate-500">Published {when(league.last_generated_at)} · expires {when(league.expires_at)}</p>
          {league.recipe_version && <p className="mt-1 break-all text-slate-500">Model {league.recipe_version}</p>}
        </li>)}</ul>}
        {!!publication?.events?.length ? <ul className="mt-4 space-y-2 text-xs">{publication.events.slice(0,8).map((event,i) => <li key={i} className="border-t border-slate-800 pt-2 text-slate-400">
          {taskLabel(event.task)} · {label(event.outcome ?? "unknown")} · {when(event.completed_at)}<br />Wait {elapsed(event.wait_seconds)} · execution {elapsed(event.runtime_seconds)}{event.scope && event.scope !== "all" ? ` · league …${event.scope.slice(-6)}` : ""}
        </li>)}</ul> : <p className="mt-4 text-xs text-slate-500">No publication execution observations available.</p>}
        {!!publication?.jobs?.length && <p className="mt-3 text-xs text-slate-500">Latest observed jobs: {publication.jobs.map(job => `${taskLabel(job.task)}: ${label(job.state ?? "unknown")}${job.coalesced != null ? ` (${job.coalesced} coalesced)` : ""}`).join(" · ")}</p>}
      </CollapsibleContent></Collapsible>
      <Collapsible className="mt-3 rounded-xl border border-slate-800 p-4">
        <CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none cursor-pointer text-sm font-semibold"><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />Database and delivery diagnostics</CollapsibleTrigger><CollapsibleContent>
        <p className="mt-2 text-xs text-slate-500">Query statistics: {useful?.database ? label(useful.database.status) : "unknown"}. Cumulative since PostgreSQL statistics reset; query text and parameters are omitted.</p>
        {!!useful?.database?.top_queries?.length && <div className="mt-3 overflow-x-auto"><Table className="w-full text-left text-xs"><TableHeader className="text-slate-500"><TableRow><TableHead className="pr-4">Query ID</TableHead><TableHead className="pr-4">Calls</TableHead><TableHead className="pr-4">Total ms</TableHead><TableHead>Mean ms</TableHead></TableRow></TableHeader><TableBody>{useful.database.top_queries.map(query => <TableRow key={query.query_id} className="border-t border-slate-800 text-slate-400"><TableCell className="py-2 pr-4">{query.query_id}</TableCell><TableCell className="pr-4 tabular-nums">{query.calls}</TableCell><TableCell className="pr-4 tabular-nums">{query.total_exec_ms}</TableCell><TableCell className="tabular-nums">{query.mean_exec_ms}</TableCell></TableRow>)}</TableBody></Table></div>}
        <p className="mt-3 text-xs text-slate-500">Delivery fingerprint cache: {useful?.source_recipe_cache ? `${useful.source_recipe_cache.entries ?? "unknown"} entries · ${useful.source_recipe_cache.hits ?? "unknown"} hits · ${useful.source_recipe_cache.misses ?? "unknown"} misses` : "unknown"}. Release drift is checked separately.</p>
      </CollapsibleContent></Collapsible>
    </section>
    <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <Tile k="Monitor observation" v={ops ? label(ops.status) : "—"} sub={ops ? `Observed ${when(ops.latest?.at)}` : "Monitoring unavailable"} tone={ops?.alerts.length ? "text-amber-200" : ""} />
      <Tile k="Open alerts" v={ops ? String(ops.alerts.length) : "—"} sub="Latest observation only" tone={ops?.alerts.length ? "text-amber-200" : ""} />
      <Tile k="Odds API remaining" v={quotaCurrent && odds?.telemetry?.remaining != null ? String(odds.telemetry.remaining) : "Unknown"} sub={`${quotaCurrent ? '' : `Stale or missing observation; last reported ${odds?.telemetry?.remaining ?? 'unknown'}. `}Reserve floor ${odds?.quota_floor ?? "?"} · reported ${when(odds?.telemetry?.observed_at)}`} tone={odds?.quota_blocked ? "text-rose-300" : !quotaCurrent ? "text-amber-200" : ""} />
      <Tile k="API memory peak" v={ops?.latest?.performance.peak_rss_bytes != null ? `${(ops.latest.performance.peak_rss_bytes / 1048576).toFixed(0)} MiB` : "—"} sub="This API process since restart" />
    </dl>
    <section aria-label="Alerts">
      <h2 className="text-lg font-semibold">Needs attention</h2>
      {!ops ? <p role="status" className="mt-2 rounded-xl border border-amber-800 p-4 text-sm">Monitoring is unavailable. This is a connection error, not a clean bill of health.</p>
        : ops.alerts.length ? <ul className="mt-2 space-y-2">{ops.alerts.map(a => <li key={a} className="rounded-xl border border-amber-800/70 bg-amber-500/5 p-3 text-sm text-amber-100">{a}</li>)}</ul>
        : <p className="mt-2 text-sm text-slate-400">No alerts in the latest observation. This is not a complete health certification.</p>}
    </section>
    <section aria-label="Provider collection">
      <h2 className="text-lg font-semibold">Provider collection</h2>
      <ul className="mt-3 grid gap-3 md:grid-cols-2">
        <li className="rounded-xl border border-slate-800 p-4 text-sm">
          <h3 className="font-semibold">The Odds API <span className="text-xs font-normal text-slate-500">{odds?.configured == null ? "unknown" : odds.configured ? "configured" : "not configured"}{odds?.quota_blocked ? " · quota guard blocking" : ""}</span></h3>
          <ul className="mt-2 space-y-1 text-xs text-slate-400">{(odds?.sports ?? []).map(s => <li key={s.sport}><span className="uppercase text-slate-300">{s.sport}</span> · {label(s.reason)}{s.window_opens_at ? ` · window opens ${when(s.window_opens_at)}` : ""}</li>)}</ul>
        </li>
        {Object.entries(props?.providers ?? {}).map(([key, p]) => <li key={key} className="rounded-xl border border-slate-800 p-4 text-sm">
          <h3 className="font-semibold">{key === "sgo" ? "SportsGameOdds" : key.startsWith("parlay") ? "ParlayAPI" : key} <span className="text-xs font-normal text-slate-500">{p.configured ? "configured" : "not configured"}{props?.enabled === false ? " · collection disabled" : ""}</span></h3>
          <p className="mt-2 flex justify-between text-xs text-slate-400"><span>Reserved today (UTC)</span><span className="tabular-nums">{p.reserved_today} / {p.daily_limit} {p.unit}</span></p>
          <span aria-hidden="true" className="mt-1 block h-2 rounded-sm bg-slate-800"><span className="block h-2 rounded-sm bg-emerald-400" style={{ width: `${Math.min(100, (p.reserved_today / Math.max(1, p.daily_limit)) * 100)}%` }} /></span>
          {p.blocked_seconds > 0 && <p className="mt-1 text-xs text-amber-200">Blocked for {p.blocked_seconds}s</p>}
        </li>)}
      </ul>
    </section>
  </div>;
}
