"use client";

import { ChevronUp } from "lucide-react";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";

/** Collapsed bar pinned to the bottom of the page; opens the promotion review in a bottom sheet. */
export function ModelChecksDock({
  counts,
  children,
}: {
  counts: { ready: number; worse: number; collecting: number; total: number };
  children: ReactNode;
}) {
  return (
    <Sheet>
      <SheetTrigger className="fixed inset-x-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-30 flex min-h-12 items-center gap-3 border-t border-slate-800 bg-slate-950/95 px-4 text-left text-sm hover:bg-slate-900 lg:bottom-0 lg:left-60">
        <span className="font-semibold">Model checks</span>
        <span className="flex flex-wrap gap-1.5">
          {counts.ready > 0 && <Badge variant="success">{counts.ready} ready for review</Badge>}
          {counts.worse > 0 && <Badge variant="danger">{counts.worse} worse</Badge>}
          <Badge variant="info">{counts.collecting} collecting</Badge>
          <Badge variant="muted" className="hidden sm:inline-flex">
            {counts.total} total
          </Badge>
        </span>
        <ChevronUp aria-hidden="true" className="ml-auto size-4 text-slate-400" />
      </SheetTrigger>
      <SheetContent side="bottom" className="max-h-[80vh] border-slate-800 bg-slate-950 lg:left-60">
        <SheetHeader className="sr-only">
          <SheetTitle>Model checks</SheetTitle>
          <SheetDescription>
            Every experiment scored against what it would replace. Refreshed daily; nothing is promoted automatically.
          </SheetDescription>
        </SheetHeader>
        <div className="overflow-y-auto px-4 pt-4 pr-16 pb-[calc(1rem+env(safe-area-inset-bottom))]">{children}</div>
      </SheetContent>
    </Sheet>
  );
}
