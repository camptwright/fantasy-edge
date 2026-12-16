import { SeasonTiles, WorkspaceStandings } from "./WorkspaceStandings";
import { WorkspaceTradeIdeas } from "./WorkspaceTradeIdeas";
import { WorkspaceRecap } from "./WorkspaceRecap";
import type { Recap, StandingsView, TradeIdeas } from "@/lib/workspace-api.generated";

type SecondaryKind = 'season' | 'standings' | 'trade' | 'recap';
type SecondaryData = StandingsView | TradeIdeas | Recap;
export function matchingGeneration(source: string | null | undefined, expected: string | null): boolean {
  return !!source && !!expected && Number.isFinite(Date.parse(source)) && Date.parse(source) === Date.parse(expected);
}

/** Independent server panels stream after the primary tool is usable. */
export async function WorkspaceSecondary({kind, pending, generation, league}: {
  kind: SecondaryKind; pending: Promise<SecondaryData | null>; generation: string | null; league: string;
}) {
  const data = await pending;
  if (data && !matchingGeneration(data.source_generated_at, generation)) return <p role="status" className="mb-4 rounded-xl border border-slate-800 p-4 text-sm text-slate-400">This panel is waiting for the matching league snapshot. Refresh shortly.</p>;
  if (kind === 'season') return <SeasonTiles standings={data as StandingsView | null} />;
  if (kind === 'standings') return <WorkspaceStandings standings={data as StandingsView | null} />;
  if (kind === 'trade') return <WorkspaceTradeIdeas ideas={data as TradeIdeas | null} league={league} />;
  return <WorkspaceRecap recap={data as Recap | null} league={league} />;
}
