import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "cn";
import type { HTMLAttributes } from "react";

// shadcn (base-nova) badge; tones map to the dashboard's verdict colours.
const badgeVariants = cva(
  "inline-flex h-fit w-fit shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium",
  {
    variants: {
      variant: {
        default: "border-slate-700 text-slate-300",
        success: "border-emerald-500/70 bg-emerald-500/10 text-emerald-200",
        info: "border-sky-700 text-sky-200",
        warning: "border-amber-700 text-amber-200",
        danger: "border-rose-800 text-rose-200",
        muted: "border-slate-800 text-slate-400",
      },
    },
    defaultVariants: { variant: "default" },
  },
);

type BadgeProps = HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>;

function Badge({ variant, className, ...props }: BadgeProps) {
  return <span data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export { Badge, badgeVariants, type BadgeProps };
