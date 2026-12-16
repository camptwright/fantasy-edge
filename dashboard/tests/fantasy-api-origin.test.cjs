const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');

test('operations can explicitly select production while workspace reads retain their configured origin',async()=>{
  const target={exports:{}};const urls=[];
  vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/fantasy-api.ts','utf8'),{
    compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020},
  }).outputText,{exports:target.exports,AbortSignal,process:{env:{FANTASY_API_TOKEN:'private',
    FANTASY_API_URL:'http://production',FANTASY_WORKSPACE_API_URL:'http://preview'}},
    fetch:async url=>{urls.push(url);return {ok:true,json:async()=>({status:'observed'})};}});
  await target.exports.fantasyApi('/api/v2/operations/usefulness',1000,{production:true});
  await target.exports.fantasyApi('/api/v2/fantasy/leagues',1000);
  await target.exports.fantasyApi('/operations/history',1000);
  assert.deepEqual(urls,['http://production/api/v2/operations/usefulness','http://preview/api/v2/fantasy/leagues','http://production/operations/history']);
});
