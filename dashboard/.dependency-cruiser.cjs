// Import rules (https://github.com/sverweij/dependency-cruiser). Run: npx depcruise src
/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: "no-circular",
      severity: "error",
      comment: "Import cycles make load order fragile",
      from: {},
      to: { circular: true },
    },
    { name: "not-to-unresolvable", severity: "error", from: {}, to: { couldNotResolve: true } },
    {
      name: "ui-stays-generic",
      severity: "error",
      comment: "shadcn primitives in components/ui may only import each other and lib helpers, never app code",
      from: { path: "(^|/)src/components/ui/" },
      to: { path: "(^|/)src/", pathNot: ["(^|/)src/components/ui/", "(^|/)src/lib/"] },
    },
  ],
  options: {
    doNotFollow: { path: "node_modules" },
    tsConfig: { fileName: "tsconfig.json" },
    enhancedResolveOptions: {
      extensions: [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json"],
      exportsFields: ["exports"],
      conditionNames: ["import", "require", "node", "default", "types"],
    },
  },
};
