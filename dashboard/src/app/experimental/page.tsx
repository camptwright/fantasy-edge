import { PageHeader } from "@/components/ui";
import { NflPredictorLab, type LabData } from "@/components/NflPredictorLab";
import { createApiLoader } from "@/lib/resilient-api";
import { FootballPropResearch, type PropResearch } from "@/components/FootballPropResearch";
import { NflPlayerLab, type PlayerLabData } from "@/components/NflPlayerLab";
import { CollegePlayerLab, type CollegeLab } from "@/components/CollegePlayerLab";
import { PromotionReview, type PromotionReviewData } from "@/components/PromotionReview";
import { TdScorerLab, type TdLabData } from "@/components/TdScorerLab";

export const dynamic = "force-dynamic";

export default async function NflPredictorPage({ searchParams }: { searchParams: Promise<{ league?: string; lab?: string; team?: string; offset?: string }> }) {
  const { league, lab: requestedLab, team, offset: rawOffset } = await searchParams;
  const offset=Math.max(0,Number.parseInt(rawOffset||'0',10)||0);
  const lab = ["players", "games", "td", "college", "periods"].includes(requestedLab || "") ? requestedLab : "players";
  const { fetchJson } = createApiLoader();
  const [review, data, props, players, college, td] = await Promise.all([
    fetchJson<PromotionReviewData>("/experiments/promotion-review", { entries: [] }),
    lab === "games" ? fetchJson<LabData>("/experiments/nfl-predictor", { status: "unavailable", games: [] }) : null,
    lab === "periods" ? fetchJson<PropResearch>("/experiments/football-props", { status: "unavailable", seasons: [], metrics: [] }) : null,
    lab === "players" ? fetchJson<PlayerLabData>(`/experiments/nfl-players${league ? `?league_id=${encodeURIComponent(league)}` : ""}`, { status: "unavailable", leagues: [], players: [] }) : null,
    lab === "college" ? fetchJson<CollegeLab>(`/experiments/college-players?compact=true&limit=50&offset=${offset}${team!==undefined?`&team=${encodeURIComponent(team)}`:''}`, {status:"unavailable",players:[],metrics:[]}) : null,
    lab === "td" ? fetchJson<TdLabData>("/experiments/td-scorers", { board: { games: [] }, record: null }) : null,
  ]);
  return <main className="mx-auto max-w-6xl p-4 sm:p-6 md:p-8">
    <PageHeader eyebrow="Experimental · not used by Best Bets" title="NFL Predictor Lab"
      description="Explore the matchup. Inspect the evidence. Test the model against entire seasons—not one standout week." />
    <p className="mb-6 rounded-lg border border-amber-800/60 bg-amber-950/20 p-4 text-sm text-amber-200">Research preview. These probabilities are not promoted to the production model and do not change your Best Bets, bankroll sizing or calibration settings.</p>
    <PromotionReview data={review} />
    <nav className="mb-6 flex flex-wrap gap-3" aria-label="Experiment selection">{[["players","NFL players"],["games","NFL games"],["td","TD scorers"],["college","College players"],["periods","Period/scorer research"]].map(([key,label])=><a key={key} aria-current={lab===key?"page":undefined} className={`rounded-sm border p-3 ${lab===key?"border-emerald-500":"border-slate-700"}`} href={`/experimental?lab=${key}${league?`&league=${encodeURIComponent(league)}`:""}`}>{label}</a>)}</nav>
    {players && <NflPlayerLab data={players} />}
    {td && <TdScorerLab data={td} />}
    <a className="my-5 block rounded-lg border border-slate-700 p-4" href="/experimental/weather">Event venue and weather evidence →</a>
    <a className="my-5 block rounded-lg border border-amber-900 p-4" href="/experimental/results">Open shared missing-result queue →</a>
    {college && <CollegePlayerLab key={`${college.selected_team}:${offset}`} data={college} />}
    {data && data.status !== "experimental" && <p role="alert" className="mb-5 rounded-lg border border-slate-700 p-4 text-sm text-slate-300">The game predictor is temporarily unavailable or has not been trained. Refresh shortly; no predictions are fabricated.</p>}
    {data && <NflPredictorLab data={data} />}
    {props && <FootballPropResearch data={props} />}
  </main>;
}
