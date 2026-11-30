// Phase 5a verification (independent tester): AWARD PARITY, Kelly Page side.
// Extracts the V5_SHARED block (fixture + expected literal) from the Worker test p25x-app/worker/test/v5-awards-parity.test.js,
// which holds the p25x.app path to the same literal, and runs Kelly Page's copies (js/awards-eval.js + js/awards-def.js, and the
// KellyAwardsShared wrapper js/awards-kelly.js) in a Node VM sandbox like meshfun-awards-test.js. Asserts:
//   * identical earned {award, tier} sets for the P25 awards at p25x trust (plain and with a /P alias over);
//   * identical defHash (definition, every earned record, the wrapper);
//   * mesh events at self trust: raw evaluator and the wrapper's feed() both give the literal;
//   * the wrapper at self trust never self-awards a P25 award (they only arrive through mergeGateway) and a merged gateway reply
//     shows the same set Kelly would show.
//   node kelly-page/tests/v5-awards-parity.js
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm'), crypto = require('crypto');
const ROOT = path.join(__dirname, '..', '..');
const JS = path.join(__dirname, '..', 'js');
const WORKER_TEST = path.join(ROOT, 'p25x-app', 'worker', 'test', 'v5-awards-parity.test.js');
let pass = 0, fail = 0;
const t = (name, ok, extra) => { if (ok) pass++; else { fail++; console.log(`FAIL ${name}`, extra === undefined ? '' : JSON.stringify(extra)); } };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const sha256 = s => crypto.createHash('sha256').update(s, 'utf8').digest('hex');

// ---- the shared block, from the Worker test file
const src = fs.readFileSync(WORKER_TEST, 'utf8');
const m = src.match(/\/\/ ==== V5-PARITY-SHARED-BEGIN[^\n]*\n([\s\S]*?)\/\/ ==== V5-PARITY-SHARED-END ====/);
t('the shared block is present in the Worker test', !!m);
const V = new Function(m[1] + '\nreturn V5_SHARED;')();
t('the shared block carries the expected literal', V.EXPECT && V.EXPECT.defHash && V.EXPECT.p25x && V.EXPECT.meshSelf);

// ---- Kelly's sandbox: the same scripts the page loads
const sb = { console, Date, JSON, Math, TextEncoder, setTimeout: () => 0, clearTimeout: () => {} };
vm.createContext(sb); sb.self = sb; sb.window = sb;
for (const f of ['awards-eval.js', 'awards-def.js', 'awards-kelly.js']) vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), sb, { filename: f });
const PA = sb.P25XAwards, DEFIN = sb.P25XAwardsDef;
t('Kelly loads the evaluator, the definition and the wrapper', !!(PA && DEFIN && sb.KellyAwardsShared));
const def = PA.load(DEFIN, { sha256 });
t('defHash: Kelly\'s definition hash equals the literal (and so the Worker\'s)', def.hash === V.EXPECT.defHash, [def.hash, V.EXPECT.defHash]);
// and it is the same hash computed from the canonical p25x-app definition file, byte for byte
const canon = PA.load(JSON.parse(fs.readFileSync(path.join(ROOT, 'p25x-app', 'contracts', 'awards', 'awards.v1.json'), 'utf8')), { sha256 });
t('defHash: Kelly\'s copy hashes like the canonical contract file', canon.hash === def.hash);

const tiers = earned => earned.map(e => `${e.award}@${e.tier}`).sort();
const p25 = list => list.filter(x => x.startsWith('p25.')).sort();

// ---- P25 awards, p25x trust
for (const o of [V.A, V.B, V.C, V.D]) {
  const plain = PA.evaluate(def, V.ctx(o, 'p25x', V.NETS), V.p25Events(false));
  const alias = PA.evaluate(def, V.ctx(o, 'p25x', V.NETS), V.p25Events(true));
  t(`${o}: P25 earned set equals the literal`, same(p25(tiers(plain.earned)), V.EXPECT.p25x[o]), [p25(tiers(plain.earned)), V.EXPECT.p25x[o]]);
  t(`${o}: with a /P alias over the set is unchanged`, same(p25(tiers(alias.earned)), V.EXPECT.p25xAlias[o]), p25(tiers(alias.earned)));
  t(`${o}: every record carries the literal defHash`, plain.earned.every(e => e.defHash === V.EXPECT.defHash));
}
// determinism / incremental: one event at a time equals the batch
{
  const evs = V.p25Events(false), ctx = V.ctx(V.A, 'p25x', V.NETS);
  let st; for (const e of evs) st = PA.evaluate(def, ctx, [e], st).state;
  const inc = PA.evaluate(def, ctx, [], st);
  t('incremental feed equals the batch (A)', same(p25(tiers(inc.earned)), V.EXPECT.p25x[V.A]), p25(tiers(inc.earned)));
}

// ---- mesh events at self trust: raw evaluator and the wrapper
{
  const raw = PA.evaluate(def, V.ctx(V.A, 'self', []), V.mesh);
  t('mesh (self): raw evaluator equals the literal', same(tiers(raw.earned), V.EXPECT.meshSelf), tiers(raw.earned));
  const mem = {};
  const store = { get: (k, d) => (k in mem ? JSON.parse(mem[k]) : d), set: (k, v) => { mem[k] = JSON.stringify(v); } };
  let now = V.S;
  const me = { owner: V.A, calls: [V.A], radios: [], keys: [] };
  const sh = sb.KellyAwardsShared.create({ store, now: () => now, me: () => me, P25XAwards: PA, def: DEFIN, sha256 });
  t('wrapper: ok() and its definition hash equals the literal', sh.ok() && sh.def().hash === V.EXPECT.defHash);
  for (const e of V.mesh) { now = e.t; const { kind, id, ...rest } = e; sh.feed(kind, rest); }
  const got = sh.earned();
  t('mesh (self): wrapper feed() equals the literal', same(tiers(got), V.EXPECT.meshSelf), tiers(got));
  t('mesh (self): wrapper records carry the literal defHash and self trust', got.every(r => r.defHash === V.EXPECT.defHash && r.trust === 'self'));

  // P25 events through the wrapper: self trust never earns a P25 award (verify = p25x), so Kelly cannot hand them out itself ...
  const mem2 = {};
  const store2 = { get: (k, d) => (k in mem2 ? JSON.parse(mem2[k]) : d), set: (k, v) => { mem2[k] = JSON.stringify(v); } };
  const sh2 = sb.KellyAwardsShared.create({ store: store2, now: () => now, me: () => me, P25XAwards: PA, def: DEFIN, sha256 });
  for (const e of V.p25Events(false)) { now = e.t; const { kind, id, ...rest } = e; sh2.feed(kind, rest); }
  t('p25 events via the wrapper at self trust earn no P25 award', p25(tiers(sh2.earned())).length === 0, tiers(sh2.earned()));
  // ... and what the gateway sends (p25x.app's earned list for A) shows the same set Kelly would display
  const gw = PA.evaluate(def, V.ctx(V.A, 'p25x', V.NETS), V.p25Events(false)).earned.filter(e => e.award.startsWith('p25.'));
  sh2.mergeGateway({ call: V.A, earned: gw, at: now });
  t('mergeGateway: Kelly shows exactly the literal P25 set', same(p25(tiers(sh2.earned())), V.EXPECT.p25x[V.A]), tiers(sh2.earned()));
  t('mergeGateway: records keep the literal defHash and p25x trust', sh2.earned().filter(r => r.award.startsWith('p25.')).every(r => r.defHash === V.EXPECT.defHash && r.trust === 'p25x'));
}

// ---- a note, not an assertion: the wrapper's ctx hard-codes nets: [] (see awards-kelly.js ctx()), so a p25x-trust evaluation
// THROUGH the wrapper could never earn p25.net. Documented by checking the evaluator itself needs nets for it.
{
  const noNets = PA.evaluate(def, V.ctx(V.A, 'p25x', []), V.p25Events(false));
  t('p25.net needs ctx.nets (the wrapper passes none, so it relies on the gateway for this award)', !tiers(noNets.earned).includes('p25.net@1') && V.EXPECT.p25x[V.A].includes('p25.net@1'));
}

console.log(`v5-awards-parity: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
