import * as React from "react";
import { cn } from "cn";

// shadcn (base-nova) table structure; each table here keeps its own density, so no default padding
function Table({ className, ...props }: React.ComponentProps<"table">) {
  return <table data-slot="table" className={cn("caption-bottom", className)} {...props} />;
}
function TableHeader(props: React.ComponentProps<"thead">) {
  return <thead data-slot="table-header" {...props} />;
}
function TableBody(props: React.ComponentProps<"tbody">) {
  return <tbody data-slot="table-body" {...props} />;
}
function TableRow(props: React.ComponentProps<"tr">) {
  return <tr data-slot="table-row" {...props} />;
}
function TableHead({ className, ...props }: React.ComponentProps<"th">) {
  return <th data-slot="table-head" className={cn("text-left", className)} {...props} />;
}
function TableCell(props: React.ComponentProps<"td">) {
  return <td data-slot="table-cell" {...props} />;
}

export { Table, TableBody, TableCell, TableHead, TableHeader, TableRow };
