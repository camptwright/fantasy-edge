import { Badge, type BadgeProps } from "@/components/ui/badge";

/** Every experiment against what it would replace (the served projection or the market). */
export type ReviewEntry = { id: string; name: string; benchmark: string; metric: string; verdict: string;
  n?: number; clusters?: number; minimum?: number; difference?: number | null; ci?: number[] | null;
  candidate_mae?: number; benchmark_mae?: number; candidate_brier?: number | null; benchmark_brier?: number | null;
  candidate_log_loss?: number; benchmark_log_loss?: number;
  note?: string; own_gate?: string };
export type PromotionReviewData = { status?: string; generated_at?: string; entries: ReviewEntry[]; candidates?: string[] };

type Variant = NonNullable<BadgeProps["variant"]>;
const VERDICT: Record<string, [string, Variant]> = {
  promotion_candidate: ["Ready for your review", "success"],
  no_clear_difference: ["No better than served", "default"],
  insufficient_data: ["Still collecting", "info"],
  own_baseline_only: ["Not compared with served", "muted"],
  worse_than_benchmark: ["Worse than served", "danger"],
};
export const verdictBadge = (verdict: string): [string, Variant] => VERDICT[verdict] ?? [verdict.replaceAll("_", " "), "default"];
/** Counts for the collapsed model-checks bar. */
export function verdictCounts(entries: ReviewEntry[]) {
  const count = (v: string) => entries.filter(e => e.verdict === v).length;
  return { ready: count("promotion_candidate"), worse: count("worse_than_benchmark"), collecting: count("insufficient_data"), total: entries.length };
}
const signed = (v?: number | null, digits = 3) => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(digits)}`;

export function result(e: ReviewEntry): string {
  if (e.candidate_brier != null && e.benchmark_brier != null)
    return `Brier ${e.candidate_brier.toFixed(3)} vs ${e.benchmark_brier.toFixed(3)}`;
  if (e.candidate_log_loss != null && e.benchmark_log_loss != null)
    return `Log loss ${e.candidate_log_loss.toFixed(3)} vs ${e.benchmark_log_loss.toFixed(3)} (${signed(e.difference)}${e.ci ? `, 95% CI ${signed(e.ci[0])} to ${signed(e.ci[1])}` : ""})`;
  if (e.candidate_mae != null && e.benchmark_mae != null)
    return `MAE ${e.candidate_mae.toFixed(2)} vs ${e.benchmark_mae.toFixed(2)} (${signed(e.difference)}${e.ci ? `, 95% CI ${signed(e.ci[0])} to ${signed(e.ci[1])}` : ""})`;
  if (e.difference != null) return `${signed(e.difference)} vs its own baseline`;
  return "No graded results yet";
}

export function PromotionReview({ data }: { data: PromotionReviewData }) {
  if (!data.entries.length) return <p role="status" className="rounded-lg border border-slate-700 p-4 text-sm text-slate-300">Promotion review not run yet. It refreshes daily.</p>;
  const ready = data.entries.filter(e => e.verdict === "promotion_candidate");
  return <section aria-label="Promotion review">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="text-lg font-semibold">Promotion review</h2>
      {data.generated_at && <p className="text-xs text-slate-500">Checked {new Date(data.generated_at).toUTCString()}</p>}
    </div>
    <p className="mt-1 text-sm text-slate-300">{ready.length ? `${ready.length} experiment${ready.length > 1 ? "s beat" : " beats"} what the app serves. Promotion is your call; nothing changes automatically.` : "Nothing beats what the app serves yet. Each experiment is scored against what it would replace, not its own baseline."}</p>
    <ul className="mt-3 divide-y divide-slate-800">{data.entries.map(e => {
      const [label, variant] = verdictBadge(e.verdict);
      return <li key={e.id} className="grid gap-1 py-3 sm:grid-cols-[1fr_auto] sm:items-start">
        <div>
          <p className="font-medium text-slate-100">{e.name}</p>
          <p className="text-xs text-slate-400">vs {e.benchmark} · {result(e)}{e.n ? ` · ${e.n.toLocaleString()} graded` : ""}{e.clusters != null && e.minimum ? ` · ${e.clusters} of ${e.minimum} needed` : ""}</p>
          {e.note && <p className="text-xs text-slate-500">{e.note}</p>}
        </div>
        <Badge variant={variant} className="px-3 py-1">{label}</Badge>
      </li>;
    })}</ul>
  </section>;
}
