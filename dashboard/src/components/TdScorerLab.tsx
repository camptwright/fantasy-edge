import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
/** Anytime-touchdown scorer lab: engine v2 touchdown rates blended with the market by position. */
type TdPlayer = { player_id: string; name: string; position: string; team: string | null; probability: number;
  fair_price: number | null; v2_probability: number; market_probability: number | null;
  best_book: string | null; best_price: number | null; edge: number | null };
type Summary = { n: number; games?: number; weeks?: number[]; observed_rate?: number;
  probability?: { log_loss: number }; v2_probability?: { log_loss: number }; market_probability?: { n: number; log_loss: number };
  blend_minus_v2?: { log_loss: number; ci: number[] | null } };
export type TdLabData = { weights?: Record<string, number>; note?: string;
  board?: { generated_at?: string; games: { game_id: string; week: number; kickoff: string; home: string | null; away: string | null; players: TdPlayer[] }[] };
  record?: { overall?: Summary; statuses?: Record<string, number> } | null;
  development?: { weeks: string; games: number; leave_one_week_out_log_loss_vs_v2: number; ci: number[] } };

const pct = (p: number | null | undefined) => p == null ? "—" : `${(p * 100).toFixed(0)}%`;
const price = (v: number | null | undefined) => v == null ? "—" : v > 0 ? `+${v}` : `${v}`;

export function TdScorerLab({ data, top = 12 }: { data: TdLabData; top?: number }) {
  const games = data.board?.games ?? [];
  const record = data.record?.overall;
  return <section id="td-lab" className="mb-10 space-y-4">
    <h2 className="text-2xl font-semibold text-slate-100">Anytime TD scorers</h2>
    <p className="text-sm text-slate-400">Engine v2 touchdown rates blended with sportsbook prices, more market weight where the market was sharper ({Object.entries(data.weights ?? {}).map(([p, w]) => `${p} ${Math.round(w * 100)}% market`).join(" · ")}). Research only; nothing is bet.</p>
    <div className="rounded-lg border border-slate-800 p-3 text-sm text-slate-300">
      {record && record.n ? <p>Live record: {record.n} frozen player-games in {record.games} games. Log loss {record.probability?.log_loss.toFixed(4)} vs engine v2 alone {record.v2_probability?.log_loss.toFixed(4)}{record.blend_minus_v2?.ci ? ` (difference 95% CI ${record.blend_minus_v2.ci[0].toFixed(4)} to ${record.blend_minus_v2.ci[1].toFixed(4)})` : ""}.</p>
        : <p>No live record yet. Forecasts freeze 0–3 hours before each kickoff and are graded once the game is final.</p>}
      {data.development && <p className="mt-1 text-xs text-slate-500">Development check ({data.development.weeks}, {data.development.games} games, leave-one-week-out): log loss {data.development.leave_one_week_out_log_loss_vs_v2} vs engine v2, 95% CI {data.development.ci[0]} to {data.development.ci[1]}. Not a live result.</p>}
    </div>
    {!games.length ? <p role="status" className="rounded-lg border border-slate-700 p-4 text-sm text-slate-300">No upcoming games with engine v2 projections yet. The board fills in as the slate is projected.</p>
      : games.map(g => <article key={g.game_id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <h3 className="font-semibold text-slate-100">{g.away ?? "?"} at {g.home ?? "?"} <span className="text-sm font-normal text-slate-400">· week {g.week} · {new Date(g.kickoff).toUTCString()}</span></h3>
        <div className="mt-2 overflow-x-auto"><Table className="w-full text-left text-sm"><TableHeader className="text-xs text-slate-400"><TableRow>{["Player", "TD chance", "Fair price", "Engine v2", "Market", "Best price"].map(h => <TableHead key={h} className="py-2 pr-4">{h}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{g.players.slice(0, top).map(p => <TableRow key={p.player_id} className="border-t border-slate-800 text-slate-200">
            <TableCell className="py-2 pr-4">{p.name} <span className="text-xs text-slate-500">{p.position}{p.team ? ` · ${p.team}` : ""}</span></TableCell>
            <TableCell className="pr-4 font-medium">{pct(p.probability)}</TableCell><TableCell className="pr-4">{price(p.fair_price)}</TableCell>
            <TableCell className="pr-4 text-slate-400">{pct(p.v2_probability)}</TableCell><TableCell className="pr-4 text-slate-400">{pct(p.market_probability)}</TableCell>
            <TableCell className="pr-4">{price(p.best_price)}{p.best_book ? <span className="block text-xs text-slate-500">{p.best_book}</span> : null}</TableCell>
          </TableRow>)}</TableBody></Table></div>
      </article>)}
  </section>;
}
