/** Every experiment against what it would replace (the served projection or the market). */
export type ReviewEntry = { id: string; name: string; benchmark: string; metric: string; verdict: string;
  n?: number; clusters?: number; minimum?: number; difference?: number | null; ci?: number[] | null;
  candidate_mae?: number; benchmark_mae?: number; candidate_brier?: number | null; benchmark_brier?: number | null;
  note?: string; own_gate?: string };
export type PromotionReviewData = { status?: string; generated_at?: string; entries: ReviewEntry[]; candidates?: string[] };

const VERDICT: Record<string, [string, string]> = {
  promotion_candidate: ["Ready for your review", "border-emerald-500 text-emerald-200"],
  no_clear_difference: ["No better than served", "border-slate-600 text-slate-300"],
  insufficient_data: ["Still collecting", "border-sky-700 text-sky-200"],
  own_baseline_only: ["Not compared with served", "border-slate-700 text-slate-400"],
  worse_than_benchmark: ["Worse than served", "border-rose-800 text-rose-200"],
};
const signed = (v?: number | null, digits = 3) => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(digits)}`;

export function result(e: ReviewEntry): string {
  if (e.candidate_brier != null && e.benchmark_brier != null)
    return `Brier ${e.candidate_brier.toFixed(3)} vs ${e.benchmark_brier.toFixed(3)}`;
  if (e.candidate_mae != null && e.benchmark_mae != null)
    return `MAE ${e.candidate_mae.toFixed(2)} vs ${e.benchmark_mae.toFixed(2)} (${signed(e.difference)}${e.ci ? `, 95% CI ${signed(e.ci[0])} to ${signed(e.ci[1])}` : ""})`;
  if (e.difference != null) return `${signed(e.difference)} vs its own baseline`;
  return "No graded results yet";
}

export function PromotionReview({ data }: { data: PromotionReviewData }) {
  if (!data.entries.length) return <p role="status" className="mb-6 rounded-lg border border-slate-700 p-4 text-sm text-slate-300">Promotion review not run yet. It refreshes daily.</p>;
  const ready = data.entries.filter(e => e.verdict === "promotion_candidate");
  return <section aria-label="Promotion review" className="mb-8 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="text-lg font-semibold">Promotion review</h2>
      {data.generated_at && <p className="text-xs text-slate-500">Checked {new Date(data.generated_at).toUTCString()}</p>}
    </div>
    <p className="mt-1 text-sm text-slate-300">{ready.length ? `${ready.length} experiment${ready.length > 1 ? "s beat" : " beats"} what the app serves. Promotion is your call; nothing changes automatically.` : "Nothing beats what the app serves yet. Each experiment is scored against what it would replace, not its own baseline."}</p>
    <ul className="mt-3 divide-y divide-slate-800">{data.entries.map(e => {
      const [label, tone] = VERDICT[e.verdict] ?? [e.verdict.replaceAll("_", " "), "border-slate-700 text-slate-300"];
      return <li key={e.id} className="grid gap-1 py-3 sm:grid-cols-[1fr_auto] sm:items-start">
        <div>
          <p className="font-medium text-slate-100">{e.name}</p>
          <p className="text-xs text-slate-400">vs {e.benchmark} · {result(e)}{e.n ? ` · ${e.n.toLocaleString()} graded` : ""}</p>
          {e.note && <p className="text-xs text-slate-500">{e.note}</p>}
        </div>
        <span className={`h-fit w-fit rounded-full border px-3 py-1 text-xs ${tone}`}>{label}</span>
      </li>;
    })}</ul>
  </section>;
}
