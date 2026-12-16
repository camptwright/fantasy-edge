"use client";
import { useEffect, useState } from "react";
import { fantasyToolHref, playerProfileHref } from "@/lib/workspace";
import { IntentLink } from "./IntentLink";

type Field = {kind: string; before: unknown; after: unknown; observed_at?: string | null};
type Brief = {status: string; generation: string; cursor?: string | null;
  changes: {player_id: string; name: string; never_drop: boolean; fields: Field[]}[]};
const label = (value: unknown) => value == null ? "not reported" : Array.isArray(value) ? value.length ? value.join(", ") : "unrostered" : typeof value === "boolean" ? value ? "protected" : "not protected" : String(value);

export function WorkspaceChangeBrief({leagueId, generation}: {leagueId: string; generation: string | null}) {
  const [data, setData] = useState<Brief | null>(null);
  useEffect(() => {
    if (!generation) return;
    const controller = new AbortController();
    const key = `fantasy-change-cursor:${leagueId}`;
    let since: string | null = null;
    try {since = localStorage.getItem(key);} catch { /* Private-browser storage may be disabled. */ }
    const params = new URLSearchParams({league: leagueId, generation});
    if (since && /^[a-f0-9]{64}$/.test(since)) params.set("since", since);
    fetch(`/api/workspace/change-brief?${params}`, {cache: "no-store", signal: controller.signal})
      .then(async response => {if (!response.ok) return; const body: Brief = await response.json();
        if (controller.signal.aborted || body.generation !== generation) return;
        setData(body);
        if (body.cursor) {try {localStorage.setItem(key, body.cursor);} catch { /* Read-only context remains usable. */ }}
      }).catch(() => {});
    return () => controller.abort();
  }, [leagueId, generation]);
  if (!data || data.generation !== generation || data.status === "awaiting_generation") return null;
  return <section aria-label="Changes since your last visit" className="mt-5 rounded-2xl border border-slate-800 bg-slate-900/40 p-5">
    <h2 className="font-semibold">Since your last visit</h2>
    {!data.changes.length ? <p className="mt-2 text-sm text-slate-400">{data.status === "baseline_saved" ? "This snapshot is your starting point. Material changes will appear on your next visit." : data.status === "earlier_visit_outside_retained_history" ? "Your earlier visit is outside the retained change history. A new starting point has been saved." : data.status === "new_week_or_rules_baseline" ? "A new week or scoring rule set has started. Projections have a new comparison baseline." : "No material changes to your tracked players."}</p> : <ul className="mt-3 space-y-3">{data.changes.map(player => <li key={player.player_id} className="text-sm">
      <IntentLink href={playerProfileHref(leagueId, player.player_id)} className="font-medium hover:underline">{player.name}</IntentLink>{player.never_drop && <span className="ml-2 text-xs text-emerald-300">Never-drop preference</span>}
      <ul className="mt-1 space-y-1 text-xs text-slate-400">{player.fields.map(field => <li key={field.kind}>{field.kind.replaceAll("_", " ")}: {label(field.before)} → {label(field.after)}{field.observed_at ? ` · observed ${new Date(field.observed_at).toLocaleString("en-US", {timeZone: "America/Chicago"})}` : " · report date unavailable"}</li>)}</ul>
    </li>)}</ul>}
    <p className="mt-3 text-xs text-slate-500">These are observed input changes. They do not establish what caused a projection to move.</p>
    <div className="mt-3 flex gap-4 text-xs text-emerald-300"><IntentLink href={fantasyToolHref("startsit", leagueId)}>Review lineup and late swaps</IntentLink><IntentLink href={fantasyToolHref("journal", leagueId)}>Your decisions</IntentLink></div>
  </section>;
}
