const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const {renderToStaticMarkup} = require('react-dom/server');

function load(path, requireModule) {
  const target = {exports:{}};
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(path,'utf8'), {
    compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX},
  }).outputText,{exports:target.exports, require:requireModule, URLSearchParams});
  return target.exports;
}
const helpers=load('src/lib/workspace.ts',require);
function secondaryModule() {
  return load('src/components/WorkspaceSecondary.tsx',id=>id.startsWith('./Workspace')
    ?new Proxy({}, {get:(_,name)=>typeof name==='string'?()=>React.createElement('div',{'data-tool':name}):undefined}):require(id));
}

async function resolveServerPanels(node) {
  if (Array.isArray(node)) return Promise.all(node.map(async (child,index)=>{
    const resolved=await resolveServerPanels(child);
    return React.isValidElement(resolved) && resolved.key == null ? React.cloneElement(resolved,{key:index}) : resolved;
  }));
  if (!React.isValidElement(node)) return node;
  if (typeof node.type === 'function' && node.type.name === 'WorkspaceSecondary') return resolveServerPanels(await node.type(node.props));
  return React.cloneElement(node,{},await resolveServerPanels(node.props.children));
}

async function page(tool, status='snapshot_available', view='fantasy', extra={}) {
  const calls=[];
  const generation='2026-10-28T12:00:00+00:00';
  const overview={status,generated_at:generation,expires_at:null,week:5,starters:[],notes:[],comparison_players:[],league_id:'a',matchup:{mine:null},lineup_changes:{status:'withheld',reason:'No evidence'}};
  const fake = () => new Proxy({}, {get: (_, name) => typeof name === 'string' ? () => React.createElement('div',{'data-tool':name}) : undefined});
  const module=load('src/app/workspace/page.tsx',id => {
    if(id==='@/lib/workspace') return helpers;
    if(id==='@/lib/workspace-view') return {hydrateOverview: row=>row};
    if(id==='@/components/WorkspaceSecondary') return secondaryModule();
    if(id==='next/link') return {default:({children,...props})=>React.createElement('a',{href:props.href},children)};
    if(id==='@/components/IntentLink') return {IntentLink:({children,...props})=>React.createElement('a',{href:props.href},children)};
    if(id==='@/lib/fantasy-api') return {fantasyApi:async path=>{
      calls.push(path);
      return path.includes('/view?') ? overview : path.endsWith('/leagues') ? {items:[{league_id:'a',name:'My league',platform:'sleeper',sport:'nfl'}]} : {source_generated_at:'2026-10-28T12:00:00Z'};
    }};
    if(id==='@/components/SnapshotWindow') return {SnapshotWindow:({children})=>children,SnapshotRetry:({everyMs})=>React.createElement('p',{'data-retry':'auto','data-every-ms':everyMs})};
    if(id.startsWith('@/components/') && !id.startsWith('@/components/ui/')) return fake();
    return require(id);
  });
  return {html:renderToStaticMarkup(await resolveServerPanels(await module.default({searchParams:Promise.resolve({tool,view,league:'a',...extra})}))),calls};
}
test('fantasy screens render only their requested tools with two bounded reads',async()=>{
  const expected={overview:['SeasonTiles','WorkspaceMatchup','WorkspaceAreTheyPlaying','QuickActions','WorkspaceChangeBrief','WorkspaceDailyBrief','PositionStrength','WorkspaceOutlook'],startsit:['WorkspaceStartSit'],team:['WorkspaceAreTheyPlaying','WorkspaceRoster','WorkspaceLineupReview'],waivers:['WorkspaceWeekUpgrades','WorkspaceEngineWaivers','WorkspacePositionLadder','WorkspaceRoster','WorkspaceResearchStatus'],players:['WorkspaceComparison','WorkspaceResearchStatus'],trade:['WorkspaceTradeIdeas','WorkspaceTrade'],league:['WorkspaceStandings','WorkspaceLeagueAnalyzer','PositionStrength'],recap:['WorkspaceRecap'],player:['WorkspacePlayerProfile'],journal:['WorkspaceDecisionHistory']};
  for(const [tool,names] of Object.entries(expected)) {
    const {html,calls}=await page(tool);
    // Trade adds one bounded read for the win-win trade finder.
    // Trade adds the trade finder read; Overview and League add the standings read.
    assert.equal(calls.length,['trade','overview','league','recap'].includes(tool) ? 3 : 2);
    if(tool === 'recap') assert.match(calls[2],/\/recap$/);
    if(tool === 'trade') assert.match(calls[2],/\/trade-ideas$/);
    if(tool === 'overview' || tool === 'league') assert.match(calls[2],/\/standings$/);
    assert.deepEqual([...html.matchAll(/data-tool="([^"]+)"/g)].map(m=>m[1]),names);
    assert.match(html,new RegExp(`tool=${tool === 'player' ? 'team' : tool}`));
    assert.match(html,/aria-label="Fantasy tools"/);
  }
});
test('missing checkpoint never mounts research tools',async()=>{
  const {html}=await page('trade','updating');
  assert.doesNotMatch(html,/data-tool=/);
  assert.match(html,/data-retry="auto"/);
  assert.doesNotMatch(html,/Check for an updated snapshot/);
});
test('Today shows the daily review without rendering trade or player selectors',async()=>{
  const {html}=await page('trade','snapshot_available','today');
  assert.match(html,/data-tool="WorkspaceDailyBrief"/);
  assert.doesNotMatch(html,/data-tool="WorkspaceTrade"|data-tool="WorkspaceComparison"/);
});

test('secondary reads start alongside overview and cannot block primary page or mix generations',async()=>{
  const calls=[];
  let resolveOverview,resolveSecondary;
  const overviewPending=new Promise(resolve=>{resolveOverview=resolve;});
  const secondaryPending=new Promise(resolve=>{resolveSecondary=resolve;});
  const generation='2026-10-28T12:00:00+00:00';
  const fake = () => new Proxy({}, {get:(_,name)=>typeof name==='string'?()=>React.createElement('div',{'data-tool':name}):undefined});
  const secondary=secondaryModule();
  const module=load('src/app/workspace/page.tsx',id=>{
    if(id==='@/lib/workspace') return helpers;
    if(id==='@/lib/workspace-view') return {hydrateOverview:row=>row};
    if(id==='@/components/WorkspaceSecondary') return secondary;
    if(id==='@/lib/fantasy-api') return {fantasyApi:path=>{
      calls.push(path);
      if(path.endsWith('/leagues')) return Promise.resolve({items:[{league_id:'a',name:'A',platform:'sleeper',sport:'nfl'}]});
      return path.includes('/view?') ? overviewPending : secondaryPending;
    }};
    if(id==='next/link') return {default:({children,...props})=>React.createElement('a',{href:props.href},children)};
    if(id==='@/components/IntentLink') return {IntentLink:({children,...props})=>React.createElement('a',{href:props.href},children)};
    if(id.startsWith('@/components/') && !id.startsWith('@/components/ui/')) return fake();
    return require(id);
  });
  const pending=module.default({searchParams:Promise.resolve({view:'fantasy',tool:'trade',league:'a'})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,3); assert.match(calls[1],/\/view\?/); assert.match(calls[2],/trade-ideas$/);
  resolveOverview({status:'snapshot_available',league_id:'a',generated_at:generation,expires_at:null,week:8,
    comparison_players:[],roster_players:[],matchup:{mine:null},lineup_changes:{status:'withheld'}});
  let timer;
  const tree=await Promise.race([pending,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Secondary request blocked primary render')),200);})]);
  clearTimeout(timer);
  assert.ok(React.isValidElement(tree));
  resolveSecondary({status:'research',source_generated_at:'2026-10-28T12:01:00Z'});
  const mismatch=await secondary.WorkspaceSecondary({kind:'trade',pending:secondaryPending,generation,league:'a'});
  assert.match(renderToStaticMarkup(mismatch),/waiting for the matching league snapshot/);
  assert.equal(secondary.matchingGeneration('2026-10-28T12:00:00Z',generation),true);
  assert.equal(secondary.matchingGeneration(null,generation),false);
});


test('non-fantasy workspaces refresh dated feeds without rendering fantasy tools',async()=>{
  for(const view of ['settings','props','markets','research']) {
    const {html}=await page('overview','snapshot_available',view);
    assert.match(html,new RegExp(`data-every-ms="${view==='research'?300000:60000}"`));
    assert.doesNotMatch(html,/data-tool="WorkspaceTrade"|data-tool="WorkspaceComparison"/);
  }
});


test('next-week waiver mode reaches API while unrelated start parameters are ignored',async()=>{
  assert.match((await page('waivers','snapshot_available','fantasy',{start:'next',horizon:'3'})).calls[1],/horizon=3&start=next/);
  assert.doesNotMatch((await page('trade','snapshot_available','fantasy',{start:'next'})).calls[1],/start=/);
  assert.doesNotMatch((await page('waivers','snapshot_available','fantasy',{start:'invalid'})).calls[1],/start=/);
});
