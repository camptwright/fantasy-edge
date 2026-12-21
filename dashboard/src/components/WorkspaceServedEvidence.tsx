import { ChevronRight } from "lucide-react"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
type Summary={n:number;independent_weeks?:number;weeks:number[];engine_mae?:number|null;sleeper_mae?:number|null;paired_difference?:number|null};
type Cohort={provider:string;capture_kind:string;current_model_version:boolean;engine_version?:string|null;all_paired:Summary;by_position?:Record<string,Summary>;by_week?:Array<Summary&{season:number|null;week:number}>};
export type ResearchEvidence={serving_override?:{status:string;approved_at:string};served_decisions?:{status:string;generated_at?:string|null};served_cohorts?:Cohort[];nba?:{status:string;statuses?:Record<string,number>|null;calibration?:Array<{model_version:string;stat:string;minutes_tier:string;n:number;model_brier:number;market_brier:number}>|null};nba_model?:{version:string};nba_availability?:{status:string;reported_at?:string|null;bound_rows?:number}};
export function WorkspaceServedEvidence({evidence}:{evidence:ResearchEvidence|null}) {
  return <section aria-label="Actual served model evidence" className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
    <h2 className="font-semibold">What the app actually serves</h2>
    <p className="mt-2 text-sm text-slate-400">The eligible NFL provider/v2 blend uses an owner override dated {evidence?.serving_override?.approved_at??'2026-10-15'}. Qualification is tracked separately. Each comparison below uses the published decision frozen before kickoff and its frozen provider baseline.</p>
    {!evidence?<p className="mt-3 text-sm">Evidence service unavailable.</p>:<>
      <p className="mt-3 text-xs text-slate-400">Capture/grade status: {evidence.served_decisions?.status.replaceAll('_',' ')??'No report yet'}</p>
      {(evidence.served_cohorts??[]).map((c,i)=><Collapsible key={i} className="mt-3 rounded-lg border border-slate-800 p-3"><CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none cursor-pointer text-sm"><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />{c.provider.toUpperCase()} · {c.capture_kind==='actual_served_decision_v1'?'Published decisions':'Frozen weight candidate'} · {c.all_paired.n} pairs · {c.current_model_version?'Current component version':'Earlier or provider-only component'}</CollapsibleTrigger><CollapsibleContent>
        <p className="mt-2 text-xs">MAE {c.all_paired.engine_mae?.toFixed(2)??'—'} vs provider {c.all_paired.sleeper_mae?.toFixed(2)??'—'} · {c.all_paired.independent_weeks??c.all_paired.weeks.length} independent weeks</p>
        <ul className="mt-2 text-xs text-slate-400">{Object.entries(c.by_position??{}).map(([p,s])=><li key={p}>{p}: {s.n} pairs · MAE {s.engine_mae?.toFixed(2)??'—'} vs {s.sleeper_mae?.toFixed(2)??'—'}</li>)}</ul>
        <ul className="mt-2 text-xs text-slate-400">{(c.by_week??[]).map(w=><li key={`${w.season}:${w.week}`}>{w.season} week {w.week}: {w.n} pairs</li>)}</ul>
      </CollapsibleContent></Collapsible>)}
      <Collapsible className="mt-4"><CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none cursor-pointer text-sm"><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />NBA real-line research</CollapsibleTrigger><CollapsibleContent><p className="mt-2 text-xs text-slate-400">Official injury evidence: {evidence.nba_availability?.status.replaceAll('_',' ')??'No report'}{evidence.nba_availability?.reported_at?` · ${evidence.nba_availability.reported_at}`:''}. NBA forecasts remain research. DNPs and pushes are tracked separately; bookmaker settlement requires verified rules.</p>
        <p className="mt-2 text-xs">{evidence.nba?.status.replaceAll('_',' ')??'No report yet'}</p>
        <ul className="mt-2 text-xs text-slate-400">{Object.entries(evidence.nba?.statuses??{}).map(([k,v])=><li key={k}>{k.replaceAll('_',' ')}: {v}</li>)}</ul>
        <ul className="mt-2 text-xs text-slate-400">{(evidence.nba?.calibration??[]).map((r,i)=><li key={i}>{r.stat.replaceAll('_',' ')} · minutes {r.minutes_tier.replaceAll('_',' ')} · {r.n} observations · Brier {r.model_brier.toFixed(3)} vs market {r.market_brier.toFixed(3)}{r.model_version!==evidence.nba_model?.version?' · Earlier version':''}</li>)}</ul>
      </CollapsibleContent></Collapsible>
    </>}
  </section>;
}
