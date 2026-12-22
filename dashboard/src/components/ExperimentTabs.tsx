"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useTransition, type ReactNode } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export type Experiment = { key: string; label: string; sport: string };

/** Experiment picker: the server renders the selected lab (children); switching navigates so each lab
 * keeps its own URL and only its data is fetched. */
export function ExperimentTabs({
  labs,
  active,
  query,
  children,
}: {
  labs: Experiment[];
  active: string;
  query: string;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const strip = useRef<HTMLDivElement>(null);
  // On a phone the strip scrolls sideways: keep the selected experiment in view.
  useEffect(() => {
    strip.current?.querySelector("[data-active]")?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [active]);
  return (
    <Tabs
      value={active}
      onValueChange={(value) => start(() => router.push(`/experimental?lab=${value}${query}`, { scroll: false }))}
    >
      <div ref={strip} className="workspace-scrollbar -mx-4 overflow-x-auto px-4 sm:mx-0 sm:overflow-visible sm:px-0">
        <TabsList
          aria-label="Experiments"
          className="h-auto! min-w-max gap-1 bg-slate-900 p-1 sm:w-full sm:min-w-0 sm:flex-wrap sm:justify-start"
        >
          {labs.map((l) => (
            <TabsTrigger
              key={l.key}
              value={l.key}
              className="min-h-10 flex-none gap-2 px-3 data-active:bg-slate-800 data-active:text-white"
            >
              {l.label}
              <span className="rounded-sm bg-slate-950/60 px-1.5 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                {l.sport}
              </span>
            </TabsTrigger>
          ))}
        </TabsList>
      </div>
      <TabsContent
        value={active}
        aria-busy={pending}
        className={`mt-5 transition-opacity ${pending ? "opacity-50" : ""}`}
      >
        {children}
      </TabsContent>
    </Tabs>
  );
}
