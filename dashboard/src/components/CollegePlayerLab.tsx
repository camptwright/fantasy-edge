"use client";
import { useState } from "react";
import {OpportunityCandidate, type OpportunityStat, type AvailabilityCandidate} from "./OpportunityCandidate";
import { NativeSelect } from "@/components/ui/form-controls";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ChevronRight } from "lucide-react"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
type Stat = OpportunityStat & {stat:string;status:string;games:number;baseline?:number;candidate?:number};
export type CollegeLab = {status:string;generated_at?:string;coverage?:Record<string,unknown>;notes?:string[];
 teams?:string[];selected_team?:string|null;view_scope?:string;
 pagination?:{offset:number;limit:number;total:number;all_players:number;next_offset:number|null};
 prospective?:{status:string;generated_at?:string;total_forecasts?:number;counts?:Record<string,number>;refresh_error?:string|null;metrics:{version:string;stat:string;n:number;baseline_mae:number;candidate_mae:number}[]};
 players:{player_id:string;name:string;team:string;conference:string;position:string;game_time:string|null;availability_candidate?:AvailabilityCandidate;stats:Stat[]}[];
 metrics:{conference:string;stat:string;samples:number;games:number;baseline_mae:number;candidate_mae:number;usage_blend_samples:number}[]};
export function CollegePlayerLab({data}:{data:CollegeLab}) {
 const teams=data.teams||Array.from(new Set(data.players.map(p=>p.team))).sort();
 const [team,setTeam]=useState(data.selected_team??teams.find(t=>t==="Texas Longhorns")??teams[0]??"");
 const pageHref=(offset:number)=>`/experimental?lab=college&team=${encodeURIComponent(team)}&offset=${offset}`;
 const players=data.players.filter(p=>p.team===team);
 const conference=players[0]?.conference;
 return <section className="my-8 space-y-3 rounded-xl border border-slate-700 p-4">
  <h2 className="text-2xl font-semibold">College Player Stat Lab · Power 4</h2>
  <Collapsible className="rounded-sm border border-cyan-900 p-3"><CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none "><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />Prospective testing · {data.prospective?.total_forecasts||0} frozen · {data.prospective?.counts?.graded||0} graded</CollapsibleTrigger><CollapsibleContent>
   <p className="text-sm">Capture and grading every 15 minutes. First eligible forecast 5 minutes–72 hours before kickoff. Original forecasts never change; grades follow corrected final stats. No automatic promotion.</p>
   <p className="text-xs">Status: {data.prospective?.status||"not started"} · Updated: {data.prospective?.generated_at||"never"}</p>
   {data.prospective?.refresh_error&&<p className="text-amber-200">Input refresh failed; no new forecasts from stale data. Existing forecasts still graded.</p>}
   <p>{Object.entries(data.prospective?.counts||{}).map(([k,v])=>`${k.replaceAll("_"," ")}: ${v}`).join(" · ")}</p>
   {!data.prospective?.metrics.length&&<p>No graded prospective evidence yet.</p>}
   {data.prospective?.metrics.map(m=><p key={`${m.version}:${m.stat}`}>{m.stat.replaceAll("_"," ")} · model {m.version.slice(0,8)} · {m.n} results · MAE baseline {m.baseline_mae.toFixed(2)} / candidate {m.candidate_mae.toFixed(2)}</p>)}
  </CollapsibleContent></Collapsible>
  <p className="text-sm text-amber-200">Retrospective 2026 evaluation, not pregame-recorded performance. ACC · Big Ten · Big 12 · SEC.</p>
  <p className="text-xs text-slate-400">Updated: {data.generated_at||"Not started"}. Minimum eight prior recorded games; missing history stays unsupported.</p>
  {data.coverage && <Collapsible><CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none "><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />Data coverage and exclusions</CollapsibleTrigger><CollapsibleContent><pre className="overflow-x-auto text-xs">{JSON.stringify(data.coverage,null,2)}</pre></CollapsibleContent></Collapsible>}
  <label className="block text-sm">Team <NativeSelect variant="plain" value={team} onChange={e=>{if(data.pagination){window.location.assign(`/experimental?lab=college&team=${encodeURIComponent(e.target.value)}`);}else{setTeam(e.target.value);}}} className="ml-2 rounded-sm border border-slate-600 bg-slate-900 p-2">{teams.map(t=><option key={t}>{t}</option>)}</NativeSelect></label>
  {data.pagination&&<div className="space-x-4 text-sm"><span>{players.length} of {data.pagination.total} team players · {data.pagination.all_players} across all teams</span>{data.pagination.offset>0&&<a href={pageHref(Math.max(0,data.pagination.offset-data.pagination.limit))}>Previous players</a>}{data.pagination.next_offset!==null&&<a href={pageHref(data.pagination.next_offset)}>Next players</a>}<p className="text-xs text-slate-400">{data.view_scope}</p></div>}
  {data.status==='experimental'&&!players.length&&<p>No players on this team/page. Select a team or return to the previous page; missing coverage is not a zero projection.</p>}
  {data.status!=="experimental" && <p>College evaluation has not run yet.</p>}
  <Collapsible><CollapsibleTrigger className="group/collapsible flex w-full items-center gap-1.5 text-left outline-none "><ChevronRight aria-hidden className="size-3.5 shrink-0 transition-transform group-data-[panel-open]/collapsible:rotate-90" />{conference||"Conference"} completed-game errors (lower MAE is better)</CollapsibleTrigger><CollapsibleContent>
   <div className="overflow-x-auto"><Table className="w-full text-left text-sm"><TableHeader><TableRow>{["Stat","Samples / games","Baseline MAE","Candidate MAE","Usage-adjusted samples"].map(h=><TableHead className="p-2" key={h}>{h}</TableHead>)}</TableRow></TableHeader><TableBody>{data.metrics.filter(m=>m.conference===conference).map(m=><TableRow key={m.stat}><TableCell className="p-2">{m.stat.replaceAll("_"," ")}</TableCell><TableCell>{m.samples} / {m.games}</TableCell><TableCell>{m.baseline_mae.toFixed(2)}</TableCell><TableCell>{m.candidate_mae.toFixed(2)}</TableCell><TableCell>{m.usage_blend_samples}</TableCell></TableRow>)}</TableBody></Table></div>
  </CollapsibleContent></Collapsible>
  <div className="grid gap-3 sm:grid-cols-2">{players.map(p=><article key={p.player_id} className="rounded-lg bg-slate-900 p-3"><h3 className="font-semibold">{p.name} · {p.position}</h3><p className="text-xs text-slate-400">{p.game_time ? `Next scheduled kickoff: ${p.game_time}`:"No known upcoming game; historical estimate only"}</p>{p.stats.map(s=><p className="text-sm text-slate-300" key={s.stat}>{s.stat.replaceAll("_"," ")}: {s.status==="ready" ? `${s.baseline?.toFixed(1)} baseline / ${s.candidate?.toFixed(1)} candidate`:`insufficient history (${s.games} games)`}</p>)}</article>)}</div>
  {players.map(p=><div key={p.player_id}><span className="text-sm">{p.name}</span><OpportunityCandidate stats={p.stats} availability={p.availability_candidate}/></div>)}
  <ul className="list-disc pl-5 text-xs text-slate-400">{data.notes?.map(n=><li key={n}>{n}</li>)}</ul>
 </section>;
}
