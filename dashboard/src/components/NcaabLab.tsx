import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { verdictBadge, type ReviewEntry } from "@/components/PromotionReview";

/** Men's college basketball efficiency model (research only): frozen forecasts next to Pinnacle. */
export type NcaabGame = {
  game_id: string;
  day: string;
  tip: string;
  status: string;
  home: string;
  away: string;
  neutral: boolean;
  model_home: number;
  pinnacle_home: number | null;
  margin: number | null;
  home_score: number | null;
  away_score: number | null;
};
export type NcaabTeam = { team: string; net: number; off: number; def: number; tempo: number; games: number };
export type NcaabLabData = {
  version?: string;
  today?: string;
  games: NcaabGame[];
  ratings: { as_of?: string | null; top: NcaabTeam[] };
  record: ReviewEntry[];
};

const pct = (p: number | null) => (p == null ? "—" : `${Math.round(p * 100)}%`);
const tipTime = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/New_York" });

function favourite(g: NcaabGame) {
  const home = g.model_home >= 0.5;
  return {
    team: home ? g.home : g.away,
    p: home ? g.model_home : 1 - g.model_home,
    pin: g.pinnacle_home == null ? null : home ? g.pinnacle_home : 1 - g.pinnacle_home,
  };
}

const STATUS: Record<string, string> = {
  in_progress: "Live",
  final: "Final",
  cancelled: "Cancelled",
  postponed: "Postponed",
};

function Result({ g }: { g: NcaabGame }) {
  if (g.home_score == null || g.away_score == null)
    return (
      <span className="whitespace-nowrap text-slate-400">
        {g.status === "scheduled" ? tipTime(g.tip) : (STATUS[g.status] ?? g.status.replaceAll("_", " "))}
      </span>
    );
  const right = g.home_score > g.away_score === g.model_home >= 0.5;
  return (
    <span className={right ? "text-emerald-300" : "text-rose-300"}>
      {g.away_score}–{g.home_score} {right ? "✓" : "✗"}
    </span>
  );
}

function Games({ title, games }: { title: string; games: NcaabGame[] }) {
  if (!games.length) return null;
  return (
    <section aria-label={title} className="rounded-lg border border-slate-800">
      <h3 className="border-b border-slate-800 px-3 py-2 text-sm font-semibold">
        {title} <span className="font-normal text-slate-400">· {games.length} games</span>
      </h3>
      <div className="sm:max-h-[32rem] sm:overflow-auto">
        <Table className="text-sm">
          <TableHeader>
            <TableRow className="text-left text-xs text-slate-400">
              <TableHead className="px-3 py-2">Matchup</TableHead>
              <TableHead className="px-3 py-2">Model pick</TableHead>
              <TableHead className="px-3 py-2 text-right">Model</TableHead>
              <TableHead className="px-3 py-2 text-right">Pinnacle</TableHead>
              <TableHead className="px-3 py-2 text-right">Result / ET</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {games.map((g) => {
              const f = favourite(g);
              const gap = f.pin == null ? null : f.p - f.pin;
              return (
                <TableRow key={g.game_id} className="border-t border-slate-800/70">
                  <TableCell className="px-3 py-2">
                    {g.away} {g.neutral ? "vs" : "@"} {g.home}
                  </TableCell>
                  <TableCell className="px-3 py-2">
                    {f.team}
                    {g.margin != null && <span className="text-slate-500"> by {Math.abs(g.margin).toFixed(1)}</span>}
                  </TableCell>
                  <TableCell className="px-3 py-2 text-right font-mono">{pct(f.p)}</TableCell>
                  <TableCell className="px-3 py-2 text-right font-mono">
                    {pct(f.pin)}
                    {gap != null && Math.abs(gap) >= 0.05 && (
                      <span className={`ml-1 text-xs ${gap > 0 ? "text-amber-300" : "text-sky-300"}`}>
                        {gap > 0 ? "+" : ""}
                        {Math.round(gap * 100)}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="px-3 py-2 text-right">
                    <Result g={g} />
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}

export function NcaabLab({ data }: { data: NcaabLabData }) {
  const today = data.games.filter((g) => g.day === data.today);
  const earlier = data.games.filter((g) => g.day !== data.today);
  return (
    <section aria-label="College basketball" className="grid gap-5">
      <div>
        <h2 className="text-xl font-semibold">
          Men&apos;s college basketball <span className="text-sm font-normal text-slate-400">{data.version}</span>
        </h2>
        <p className="mt-1 text-sm text-slate-300">
          Win chances from opponent-adjusted efficiency ratings, frozen before tip-off. Pinnacle is shown for
          comparison; a coloured number is the model minus Pinnacle in points where they differ by 5 or more. The model
          trails the market in backtests, so read it as a second opinion, not a bet.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {data.record.map((e) => {
          const [label, variant] = verdictBadge(e.verdict);
          return (
            <div key={e.id} className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium">vs {e.benchmark.split(" (")[0]}</p>
                <Badge variant={variant}>{label}</Badge>
              </div>
              <p className="mt-1 font-mono text-sm">
                {e.candidate_log_loss != null
                  ? `${e.candidate_log_loss.toFixed(3)} vs ${e.benchmark_log_loss?.toFixed(3)}`
                  : "—"}{" "}
                <span className="font-sans text-xs text-slate-400">log loss, lower is better</span>
              </p>
              <p className="text-xs text-slate-400">
                {(e.n ?? 0).toLocaleString()} graded games · {e.clusters ?? 0} of {e.minimum ?? 30} game days
              </p>
            </div>
          );
        })}
      </div>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="grid content-start gap-5">
          {!data.games.length && (
            <p role="status" className="rounded-lg border border-slate-800 p-4 text-sm text-slate-300">
              No forecasts for today or yesterday yet. They are frozen every two hours on game days.
            </p>
          )}
          <Games title="Today" games={today} />
          <Games title="Yesterday" games={earlier} />
        </div>
        <section aria-label="Top 25 ratings" className="h-fit rounded-lg border border-slate-800">
          <h3 className="border-b border-slate-800 px-3 py-2 text-sm font-semibold">
            Top 25 <span className="font-normal text-slate-400">· as of {data.ratings.as_of ?? "—"}</span>
          </h3>
          <Table className="text-sm">
            <TableHeader>
              <TableRow className="text-left text-xs text-slate-400">
                <TableHead className="px-2 py-1.5">#</TableHead>
                <TableHead className="px-2 py-1.5">Team</TableHead>
                <TableHead className="px-2 py-1.5 text-right" title="Points per 100 possessions better than average">
                  Net
                </TableHead>
                <TableHead className="px-2 py-1.5 text-right">Off</TableHead>
                <TableHead className="px-2 py-1.5 text-right">Def</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.ratings.top.map((t, i) => (
                <TableRow key={t.team} className="border-t border-slate-800/70">
                  <TableCell className="px-2 py-1.5 text-slate-400">{i + 1}</TableCell>
                  <TableCell className="px-2 py-1.5">{t.team}</TableCell>
                  <TableCell className="px-2 py-1.5 text-right font-mono">
                    {t.net > 0 ? "+" : ""}
                    {t.net.toFixed(1)}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-right font-mono text-slate-300">{t.off.toFixed(1)}</TableCell>
                  <TableCell className="px-2 py-1.5 text-right font-mono text-slate-300">{t.def.toFixed(1)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      </div>
    </section>
  );
}
