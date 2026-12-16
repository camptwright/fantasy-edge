const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');

function guard(){
 const target={exports:{}},timers=new Map(),assigned=[];let id=0;
 const window={location:{href:'https://sports.example/workspace?view=today',origin:'https://sports.example',assign:url=>assigned.push(url)}};
 vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/navigation-guard.ts','utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,
  {exports:target.exports,URL,window,setTimeout:(fn,ms)=>{timers.set(++id,{fn,ms});return id;},clearTimeout:key=>timers.delete(key)});
 return {...target.exports,timers,assigned,window};
}
test('stalled navigation falls back once to its exact same-origin destination',()=>{
 const g=guard();g.beginNavigation('/workspace?view=trade&league=L');
 assert.equal(g.navigationPending(),true);
 assert.equal([...g.timers.values()][0].ms,5000);
 [...g.timers.values()][0].fn();
 assert.deepEqual(g.assigned,['https://sports.example/workspace?view=trade&league=L']);
 assert.equal(g.navigationPending(),false);
});
test('committed navigation cancels fallback; stale mounts cannot cancel a pending target',()=>{
 const g=guard();g.beginNavigation('/workspace?view=fantasy');
 g.completeNavigation(g.window.location.href);assert.equal(g.navigationPending(),true);
 g.window.location.href='https://sports.example/workspace?view=fantasy';g.completeNavigation(g.window.location.href);
 assert.equal(g.timers.size,0);assert.equal(g.navigationPending(),false);
});
test('a newer click replaces an old timeout and external or same-page links never redirect',()=>{
 const g=guard();g.beginNavigation('/workspace?view=trade');g.beginNavigation('/workspace?view=settings');
 assert.equal(g.timers.size,1);[...g.timers.values()][0].fn();assert.equal(g.assigned[0],'https://sports.example/workspace?view=settings');
 const h=guard();h.beginNavigation('https://unrelated.example/');h.beginNavigation(h.window.location.href);
 assert.equal(h.timers.size,0);
});
