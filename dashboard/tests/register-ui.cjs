// Lets the vm-loaded components under test import the shadcn primitives in src/components/ui
// (Node can't resolve the "@/" alias or compile .tsx on its own). Usage: node --require ./tests/register-ui.cjs --test tests/
const Module = require("node:module");
const path = require("node:path");
const fs = require("node:fs");
const ts = require("typescript");

const src = path.join(__dirname, "..", "src");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  if (request.startsWith("@/components/ui/") || request === "@/lib/utils") {
    const base = path.join(src, request.slice(2));
    for (const ext of [".tsx", ".ts"]) if (fs.existsSync(base + ext)) return base + ext;
  }
  return resolve.call(this, request, ...rest);
};
for (const ext of [".tsx", ".ts"]) {
  require.extensions[ext] ??= (module, filename) => {
    const { outputText } = ts.transpileModule(fs.readFileSync(filename, "utf8"), {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.ReactJSX,
        target: ts.ScriptTarget.ES2020,
        esModuleInterop: true,
      },
    });
    module._compile(outputText, filename);
  };
}
