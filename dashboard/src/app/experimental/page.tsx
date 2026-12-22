import { NflPredictorLab, type LabData } from "@/components/NflPredictorLab";
import { createApiLoader } from "@/lib/resilient-api";
import { FootballPropResearch, type PropResearch } from "@/components/FootballPropResearch";
import { NflPlayerLab, type PlayerLabData } from "@/components/NflPlayerLab";
import { CollegePlayerLab, type CollegeLab } from "@/components/CollegePlayerLab";
import { PromotionReview, verdictCounts, type PromotionReviewData } from "@/components/PromotionReview";
import { TdScorerLab, type TdLabData } from "@/components/TdScorerLab";
import { NcaabLab, type NcaabLabData } from "@/components/NcaabLab";
import { ExperimentTabs, type Experiment } from "@/components/ExperimentTabs";
import { ModelChecksDock } from "@/components/ModelChecksDock";

export const dynamic = "force-dynamic";

const LABS: Experiment[] = [
  { key: "players", label: "Player projections", sport: "NFL" },
  { key: "games", label: "Game predictor", sport: "NFL" },
  { key: "td", label: "TD scorers", sport: "NFL" },
  { key: "hoops", label: "College hoops", sport: "NCAAB" },
  { key: "college", label: "College players", sport: "NCAAF" },
  { key: "periods", label: "Period & scorer research", sport: "NFL" },
];

export default async function ExperimentalPage({ searchParams }: { searchParams: Promise<{ league?: string; lab?: string; team?: string; offset?: string }> }) {
  const { league, lab: requestedLab, team, offset: rawOffset } = await searchParams;
  const offset=Math.max(0,Number.parseInt(rawOffset||'0',10)||0);
  const lab = LABS.some(l => l.key === requestedLab) ? requestedLab! : "players";
  const { fetchJson } = createApiLoader();
  const [review, data, props, players, college, td, hoops] = await Promise.all([
    fetchJson<PromotionReviewData>("/experiments/promotion-review", { entries: [] }),
    lab === "games" ? fetchJson<LabData>("/experiments/nfl-predictor", { status: "unavailable", games: [] }) : null,
    lab === "periods" ? fetchJson<PropResearch>("/experiments/football-props", { status: "unavailable", seasons: [], metrics: [] }) : null,
    lab === "players" ? fetchJson<PlayerLabData>(`/experiments/nfl-players${league ? `?league_id=${encodeURIComponent(league)}` : ""}`, { status: "unavailable", leagues: [], players: [] }) : null,
    lab === "college" ? fetchJson<CollegeLab>(`/experiments/college-players?compact=true&limit=50&offset=${offset}${team!==undefined?`&team=${encodeURIComponent(team)}`:''}`, {status:"unavailable",players:[],metrics:[]}) : null,
    lab === "td" ? fetchJson<TdLabData>("/experiments/td-scorers", { board: { games: [] }, record: null }) : null,
    lab === "hoops" ? fetchJson<NcaabLabData>("/experiments/college-basketball", { games: [], ratings: { top: [] }, record: [] }) : null,
  ]);
  return <main className="mx-auto max-w-6xl p-4 pb-20 sm:p-6 sm:pb-20 md:p-8 md:pb-20">
    <header className="mb-4 flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
      <div>
        <p className="text-xs font-bold uppercase tracking-[.15em] text-emerald-400">Experimental · not used by Best Bets</p>
        <h1 className="mt-1 text-2xl font-bold sm:text-3xl">Model lab</h1>
        <p className="mt-1 text-sm text-amber-200/90">Research previews. Nothing here changes Best Bets, bankroll sizing or calibration.</p>
      </div>
      <nav aria-label="Lab tools" className="flex flex-wrap gap-2 text-sm">
        <a className="rounded-md border border-slate-700 px-3 py-2 text-slate-300 hover:bg-slate-900" href="/experimental/weather">Venue &amp; weather</a>
        <a className="rounded-md border border-amber-900 px-3 py-2 text-amber-200 hover:bg-slate-900" href="/experimental/results">Missing results</a>
      </nav>
    </header>
    <ExperimentTabs labs={LABS} active={lab} query={league ? `&league=${encodeURIComponent(league)}` : ""}>
      {players && <NflPlayerLab data={players} />}
      {td && <TdScorerLab data={td} />}
      {hoops && <NcaabLab data={hoops} />}
      {college && <CollegePlayerLab key={`${college.selected_team}:${offset}`} data={college} />}
      {data && data.status !== "experimental" && <p role="alert" className="mb-5 rounded-lg border border-slate-700 p-4 text-sm text-slate-300">The game predictor is temporarily unavailable or has not been trained. Refresh shortly; no predictions are fabricated.</p>}
      {data && <NflPredictorLab data={data} />}
      {props && <FootballPropResearch data={props} />}
    </ExperimentTabs>
    <ModelChecksDock counts={verdictCounts(review.entries)}><PromotionReview data={review} /></ModelChecksDock>
  </main>;
}
