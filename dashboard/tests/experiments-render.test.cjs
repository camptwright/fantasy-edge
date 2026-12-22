const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const {renderToStaticMarkup} = require('react-dom/server');

function load(path) {
  const target = {exports: {}};
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(path, 'utf8'), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020},
  }).outputText, {exports: target.exports, require});
  return target.exports;
}

test('promotion review shows each experiment against what it would replace', () => {
  const {PromotionReview} = load('src/components/PromotionReview.tsx');
  const entries = [
    {id: 'c', name: 'Consensus', benchmark: 'Served projection', metric: 'MAE', verdict: 'no_clear_difference',
     n: 1569, candidate_mae: 6.866, benchmark_mae: 6.854, difference: 0.0122, ci: [-0.0658, 0.0966]},
    {id: 'w', name: 'Win probability', benchmark: 'Coin flip', metric: 'Brier', verdict: 'insufficient_data',
     n: 27, candidate_brier: 0.2602, benchmark_brier: 0.25, note: 'not yet better than a coin flip'},
  ];
  const html = renderToStaticMarkup(React.createElement(PromotionReview, {data: {entries, generated_at: '2026-12-17T08:00:00Z'}}));
  assert.match(html, /Nothing beats what the app serves yet/);
  assert.match(html, /MAE 6.87 vs 6.85 \(\+0.012, 95% CI -0.066 to \+0.097\)/);
  assert.match(html, /Brier 0.260 vs 0.250/);
  assert.match(html, /No better than served/);
  assert.match(html, /not yet better than a coin flip/);
  const ready = renderToStaticMarkup(React.createElement(PromotionReview, {data: {entries: [{...entries[0], verdict: 'promotion_candidate'}]}}));
  assert.match(ready, /1 experiment beats what the app serves/);
  assert.match(renderToStaticMarkup(React.createElement(PromotionReview, {data: {entries: []}})), /not run yet/);
});

test('TD scorer lab lists the board and says when there is no live record', () => {
  const {TdScorerLab} = load('src/components/TdScorerLab.tsx');
  const player = (name, p) => ({player_id: name, name, position: 'RB', team: 'SF', probability: p, fair_price: 130,
    v2_probability: 0.41, market_probability: 0.45, best_book: 'draftkings', best_price: 160, edge: 0.05});
  const data = {weights: {RB: 1}, record: {overall: {n: 0}},
    board: {games: [{game_id: 'g', week: 15, kickoff: '2026-12-18T01:15:00Z', home: 'LAC', away: 'SF',
      players: [player('Low', 0.2), player('High', 0.43)]}]},
    development: {weeks: '2026 weeks 6-14', games: 128, leave_one_week_out_log_loss_vs_v2: -0.0053, ci: [-0.0099, -0.0012]}};
  const html = renderToStaticMarkup(React.createElement(TdScorerLab, {data}));
  assert.match(html, /SF at LAC/);
  assert.match(html, /No live record yet/);
  assert.match(html, /RB 100% market/);
  assert.match(html, /\+160/);
  assert.match(html, /Not a live result/);
  const empty = renderToStaticMarkup(React.createElement(TdScorerLab, {data: {board: {games: []}, record: null}}));
  assert.match(empty, /No upcoming games/);
});

test('college hoops lab shows the model next to Pinnacle, the record and the top 25', () => {
  const {NcaabLab} = load('src/components/NcaabLab.tsx');
  const game = (id, day, extra) => ({game_id: id, day, tip: '2026-12-21T23:00:00Z', status: 'scheduled', home: 'Duke', away: 'Army',
    neutral: false, model_home: 0.9, pinnacle_home: 0.8, margin: 15.2, home_score: null, away_score: null, ...extra});
  const data = {version: 'ncaab-eff-v2', today: '2026-12-21',
    games: [game('a', '2026-12-21'), game('c', '2026-12-21', {status: 'in_progress', home: 'Kansas'}), game('b', '2026-12-20', {status: 'final', model_home: 0.3, pinnacle_home: null, home_score: 70, away_score: 60})],
    ratings: {as_of: '2026-12-21', top: [{team: 'Duke', net: 30.1, off: 125.2, def: 95.1, tempo: 68, games: 12}]},
    record: [{id: 'r', name: 'x', benchmark: 'Pinnacle (last pre-tip moneyline)', metric: 'log loss', verdict: 'insufficient_data',
      n: 45, clusters: 1, minimum: 30, candidate_log_loss: 0.48, benchmark_log_loss: 0.5}]};
  const html = renderToStaticMarkup(React.createElement(NcaabLab, {data}));
  assert.match(html, /Army @ Duke/);
  assert.match(html, /90%.*80%.*\+10/s);            // model vs Pinnacle, gap shown when 5+ points
  assert.match(html, /60–70 ✗/);                     // model picked Army (30% home), Duke won
  assert.match(html, /vs Pinnacle.*Still collecting/s);
  assert.match(html, /1 of 30 game days/);
  assert.match(html, /\+30\.1/);
  assert.match(html, />Live</);
  assert.doesNotMatch(html, /in_progress/);
});
