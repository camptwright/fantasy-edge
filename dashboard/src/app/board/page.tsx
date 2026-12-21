import { MarketBadge, PageHeader, formatPercent, formatPrice } from "@/components/ui";
import { createApiLoader } from "@/lib/resilient-api";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Prop = { id: string; player_name: string; stat_type: string; source: string;
  line: number; over_price_american: number | null; under_price_american: number | null;
  edge_percent: number | null; under_edge_percent: number | null };

type Signal = {
  id: string;
  sport: string;
  market: string;
  selection: string;
  bookmaker: string;
  price_american: number | null;
  model_probability: number;
  fair_probability: number | null;
  implied_probability: number | null;
  ev_percent: number;
  matchup: string;
  game_time: string | null;
  game_status: string;
};

type Ranking = { team_id: string; team_name: string; rating: number };

const SPORTS = ["nfl", "ncaaf", "nba", "mlb", "nhl"] as const;
// Unbounded rendering of every priced signal made this page ~1MB of HTML
// once it covered all five sports (found live: 624 rows) - fine on
// desktop, not on a phone. Capped at the highest-EV rows per sport, with
// an explicit "top N of M" note rather than silently truncating.
const MAX_SIGNALS_PER_SPORT = 40;

// Static generation happens during the image build, before the API and its
// database are available - same reasoning as the Fantasy page.
export const dynamic = "force-dynamic";

export default async function BoardPage() {
  const { fetchJson, failures } = createApiLoader();
  const results = await Promise.all(
    SPORTS.map(async (sport) => {
      const [allSignals, sportRankings, props] = await Promise.all([
        fetchJson<Signal[]>(`/signals?sport=${sport}`, []),
        fetchJson<Ranking[]>(`/rankings/${sport}`, []),
        fetchJson<Prop[]>(`/props/live?sport=${sport}&limit=40`, []),
      ]);
      const sorted = [...allSignals].sort((a, b) => b.ev_percent - a.ev_percent);
      return {
        sport,
        signals: sorted.slice(0, MAX_SIGNALS_PER_SPORT),
        totalSignals: allSignals.length,
        rankings: sportRankings,
        props,
      };
    }),
  );

  return (
    <main className="mx-auto max-w-6xl p-4 sm:p-6 md:p-8">
      <PageHeader
        eyebrow="Elo baseline · not calibrated, not a claim of accuracy"
        title="Board"
        description="Team signals, fresh model-qualified player props, and current rankings across every sport this app tracks."
      />

      {failures.length > 0 && <p role="alert" className="mb-4 text-amber-300">Some board feeds are unavailable. Refresh to retry.</p>}
      {results.map(({ sport, signals: sportSignals, totalSignals, rankings: sportRankings, props }) => (
        <section key={sport} className="mb-10">
          <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-xl font-semibold uppercase sm:text-2xl">{sport}</h2>
            {totalSignals > sportSignals.length && (
              <span className="text-xs text-slate-500">
                Top {sportSignals.length} of {totalSignals} by EV%
              </span>
            )}
          </div>
          <div className="grid gap-6 lg:grid-cols-3">
            <div className="min-w-0 lg:col-span-2">
              {sportSignals.length === 0 ? (
                <p className="rounded-lg border border-slate-700 p-6 text-sm text-slate-400">
                  No priced signals yet for {sport}.
                </p>
              ) : (
                <div className="overflow-x-auto rounded-lg border border-slate-700">
                  <Table className="w-full min-w-[720px] text-left text-sm">
                    <TableHeader className="border-b border-slate-700 text-xs uppercase text-slate-500">
                      <TableRow>
                        <TableHead className="px-3 py-3">Matchup</TableHead>
                        <TableHead className="px-3 py-3">Market</TableHead>
                        <TableHead className="px-3 py-3">Selection</TableHead>
                        <TableHead className="px-3 py-3">Price</TableHead>
                        <TableHead className="px-3 py-3">Model</TableHead>
                        <TableHead className="px-3 py-3">Implied</TableHead>
                        <TableHead className="px-3 py-3">EV%</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {sportSignals.map((signal) => (
                        <TableRow key={signal.id} className="border-b border-slate-800 last:border-0">
                          <TableCell className="px-3 py-3 text-slate-300">{signal.matchup}</TableCell>
                          <TableCell className="px-3 py-3">
                            <MarketBadge market={signal.market} />
                          </TableCell>
                          <TableCell className="px-3 py-3 font-medium text-slate-100">{signal.selection}</TableCell>
                          <TableCell className="px-3 py-3 font-mono text-slate-300">{formatPrice(signal.price_american)}</TableCell>
                          <TableCell className="px-3 py-3 font-mono text-slate-300">
                            {formatPercent(signal.model_probability * 100)}
                          </TableCell>
                          <TableCell className="px-3 py-3 font-mono text-slate-300">
                            {formatPercent(signal.implied_probability !== null ? signal.implied_probability * 100 : null)}
                          </TableCell>
                          <TableCell className="px-3 py-3 font-mono text-emerald-400">{signal.ev_percent.toFixed(1)}%</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </div>
            <div>
              <h3 className="mb-2 text-sm uppercase text-slate-500">Rankings</h3>
              {sportRankings.length === 0 ? (
                <p className="rounded-lg border border-slate-700 p-4 text-sm text-slate-400">No ratings yet.</p>
              ) : (
                <ol className="space-y-1 rounded-lg border border-slate-700 p-4 text-sm">
                  {sportRankings.slice(0, 15).map((team, index) => (
                    <li key={team.team_id} className="flex justify-between gap-3">
                      <span className="truncate text-slate-300">
                        {index + 1}. {team.team_name}
                      </span>
                      <span className="shrink-0 font-mono text-slate-500">{team.rating.toFixed(0)}</span>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
          <h3 className="mb-2 mt-6 text-sm uppercase text-slate-400">Player props · up to 40 qualified offers by edge</h3>
          {props.length === 0 ? <p className="text-sm text-slate-400">No fresh, model-qualified pregame props. Offers expire when stale; ingestion alone does not qualify a bet.</p> : (
            <div className="overflow-x-auto rounded-lg border border-slate-700">
              <Table className="w-full text-left text-sm">
                <TableHeader><TableRow><TableHead className="p-3">Player / market</TableHead><TableHead className="p-3">Book / feed</TableHead><TableHead className="p-3">Line</TableHead><TableHead className="p-3">Over price / edge</TableHead><TableHead className="p-3">Under price / edge</TableHead></TableRow></TableHeader>
                <TableBody>{props.map(p => <TableRow key={p.id} className="border-t border-slate-800">
                  <TableCell className="p-3">{p.player_name} · {p.stat_type.replaceAll('_', ' ')}</TableCell>
                  <TableCell className="p-3">{p.source}</TableCell><TableCell className="p-3">{p.line}</TableCell>
                  <TableCell className="p-3">{formatPrice(p.over_price_american)} / {formatPercent(p.edge_percent)}</TableCell>
                  <TableCell className="p-3">{formatPrice(p.under_price_american)} / {formatPercent(p.under_edge_percent)}</TableCell>
                </TableRow>)}</TableBody>
              </Table>
            </div>
          )}
        </section>
      ))}
    </main>
  );
}
