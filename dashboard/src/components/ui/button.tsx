"use client";

import { Button as ButtonPrimitive } from "@base-ui/react/button";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "cn";

// shadcn (base-nova) button on the dashboard's slate/emerald palette. "plain" + size "none" keep only
// Base UI's button behaviour, for one-off buttons that carry their own classes.
const buttonVariants = cva("select-none disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg]:shrink-0", {
  variants: {
    variant: {
      primary: "bg-emerald-500 font-semibold text-slate-950 hover:bg-emerald-400",
      secondary: "border border-slate-700 bg-slate-900 text-slate-100 hover:bg-slate-800",
      ghost: "text-slate-300 hover:bg-slate-800 hover:text-white",
      plain: "",
    },
    size: {
      default: "inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 text-sm disabled:opacity-50",
      sm: "inline-flex min-h-9 items-center justify-center gap-1.5 rounded-md px-3 text-sm disabled:opacity-50",
      none: "",
    },
  },
  defaultVariants: { variant: "secondary", size: "default" },
});

type ButtonProps = Omit<ButtonPrimitive.Props, "className"> &
  VariantProps<typeof buttonVariants> & { className?: string };

function Button({ variant, size, className, ...props }: ButtonProps) {
  return <ButtonPrimitive data-slot="button" className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}

export { Button, buttonVariants, type ButtonProps };
