const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');
const target={exports:{}};
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/components/IntentLink.tsx','utf8'),{
  compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2022},
}).outputText,{exports:target.exports,require:id=>id==='@/lib/navigation-guard'?{}:id==='next/navigation'?{}:id==='next/link'?{}:require(id),Date});
test('intent prefetch is internal, bounded per target, and expires for new snapshots',()=>{
  const allow=target.exports.allowIntentPrefetch;
  assert.equal(allow('https://external.example',100),false);
  assert.equal(allow('//external.example',100),false);
  assert.equal(allow('/workspace?tool=team',100),true);
  assert.equal(allow('/workspace?tool=team',15000),false);
  assert.equal(allow('/workspace?tool=team',15100),true);
  const source=fs.readFileSync('src/components/IntentLink.tsx','utf8');
  assert.match(source,/prefetch=\{false\}/);
  assert.match(source,/onMouseLeave/); assert.match(source,/onBlur/);
});
