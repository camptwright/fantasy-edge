"use client";

import * as React from "react";
import { Input as InputPrimitive } from "@base-ui/react/input";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "cn";

// shadcn (base-nova) input, textarea and native-select on the dashboard palette.
// "plain" keeps only behaviour, for controls that carry their own classes.
const controlVariants = cva("min-w-0 disabled:cursor-not-allowed disabled:opacity-50", {
  variants: {
    variant: {
      default:
        "w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500",
      plain: "",
    },
  },
  defaultVariants: { variant: "default" },
});
type Variant = VariantProps<typeof controlVariants>;

function TextInput({ className, variant, ...props }: React.ComponentProps<"input"> & Variant) {
  return <InputPrimitive data-slot="input" className={cn(controlVariants({ variant }), className)} {...props} />;
}
function Textarea({ className, variant, ...props }: React.ComponentProps<"textarea"> & Variant) {
  return <textarea data-slot="textarea" className={cn(controlVariants({ variant }), className)} {...props} />;
}
function NativeSelect({ className, variant, ...props }: React.ComponentProps<"select"> & Variant) {
  return <select data-slot="native-select" className={cn(controlVariants({ variant }), className)} {...props} />;
}

export { NativeSelect, TextInput, Textarea, controlVariants };
