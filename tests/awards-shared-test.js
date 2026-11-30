// Kelly Page's copies of the SHARED awards definition + evaluator (docs/site-v2/awards-spec.md section 1.2): byte-identical
// to p25x-app/contracts/awards/, awards-def.js = prefix + the definition's exact bytes + suffix, and EVERY shared vector
// (contracts/awards/vectors/*.json) gives the same answer through Kelly's copy. Also the gateway's copies.
//   node kelly-page/tests/awards-shared-test.js     (or VS Code's ELECTRON_RUN_AS_NODE, see CLAUDE.md)
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm'), crypto = require('crypto'), assert = require('assert');
const ROOT = path.join(__dirname, '..', '..'), CANON = path.join(ROOT, 'p25x-app', 'contracts', 'awards');
const KJS = path.join(__dirname, '..', 'js'), GW = path.join(ROOT, 'tools', 'p25x-fault-finding-page');
let pass = 0, fail = 0;
const t = (name, fn) => { try { fn(); pass++; } catch (e) { fail++; console.log(`FAIL ${name}: ${e.message.split('\n')[0]}`); } };
const read = p => fs.readFileSync(p);
const sha256 = s => crypto.createHash('sha256').update(s, 'utf8').digest('hex');

// ---- 1 byte identity
for (const dir of [KJS, GW]) {
  const where = path.relative(ROOT, dir);
  t(`${where}/awards-eval.js is a byte copy`, () => assert.ok(read(path.join(dir, 'awards-eval.js')).equals(read(path.join(CANON, 'awards-eval.js')))));
  for (const f of fs.readdirSync(CANON).filter(x => /^awards\.v\d+\.json$/.test(x))) {
    t(`${where}/${f} is a byte copy (no CRLF)`, () => assert.ok(read(path.join(dir, f)).equals(read(path.join(CANON, f)))));
  }
}
const newest = fs.readdirSync(CANON).filter(x => /^awards\.v\d+\.json$/.test(x)).sort((a, b) => parseInt(a.slice(8)) - parseInt(b.slice(8))).pop();
t('awards-def.js = "self.P25XAwardsDef = " + the newest definition\'s exact bytes + ";\\n"', () => {
  const want = Buffer.concat([Buffer.from('self.P25XAwardsDef = '), read(path.join(CANON, newest)), Buffer.from(';\n')]);
  assert.ok(read(path.join(KJS, 'awards-def.js')).equals(want));
});
t('awards-def.js runs as a script and yields the same object', () => {
  const sb = { self: {} }; vm.createContext(sb); vm.runInContext(read(path.join(KJS, 'awards-def.js')).toString('utf8'), sb);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(sb.self.P25XAwardsDef)), JSON.parse(read(path.join(CANON, newest)).toString('utf8')));
});
t('the evaluator loads as a plain <script> (window.P25XAwards) too', () => {
  const sb = { self: null }; sb.self = sb; vm.createContext(sb); vm.runInContext(read(path.join(KJS, 'awards-eval.js')).toString('utf8'), sb);
  assert.ok(sb.P25XAwards && typeof sb.P25XAwards.evaluate === 'function');
});
t('.gitattributes keeps the copies byte-exact (-text)', () => {
  const ga = read(path.join(ROOT, '.gitattributes')).toString('utf8');
  for (const p of ['kelly-page/js/awards*.json -text', 'kelly-page/js/awards-eval.js -text', 'kelly-page/js/awards-def.js -text']) assert.ok(ga.includes(p), p);
});

// ---- 2 every shared vector through Kelly's copy (the same projection as the canonical test)
const P25XAwards = require(path.join(KJS, 'awards-eval.js'));
const picks = (o, keys) => Object.fromEntries(keys.map(k => [k, o[k]]));
const ctxFor = (v, c) => {
  const ctx = Object.assign({}, v.ctx, c.ctx || {});
  if (typeof c.me === 'string') ctx.me = { owner: c.me, calls: [c.me], radios: [], keys: [] };
  if (c.trust) ctx.trust = c.trust;
  return ctx;
};
const earnedStr = r => r.earned.map(e => `${e.award}@${e.tier}/${e.trust}`).sort();
function project(def, v, c, expect) {
  const ctx = ctxFor(v, c), events = v.events.concat(c.events || []), out = {};
  if (v.op === 'migrate') {
    const m = P25XAwards.migrateKellyS2(def, v.input);
    out.migrated = m.map(e => `${e.award}@${e.tier}@${e.at}`);
    out.classic = P25XAwards.classicS2(def, v.input).map(x => x.badge);
    return out;
  }
  if (v.op === 'peers') { out.results = v.cases.map(x => P25XAwards.isPeer(def, x.peer, ctx.me, x.trust, ctx.aliases).ok); return out; }
  if (v.op === 'findQsos') { out.found = P25XAwards.findQsos(def, v.overs).map(q => picks(q, Object.keys(expect.found[0] || {}))); return out; }
  const r = P25XAwards.evaluate(def, ctx, events);
  out.earned = earnedStr(r);
  if (expect.progress) out.progress = Object.fromEntries(Object.keys(expect.progress).map(id => [id, picks(r.progress[id], Object.keys(expect.progress[id]))]));
  if (expect.qso) {
    const meO = P25XAwards.ownerOf(ctx.aliases, ctx.me.owner);
    out.qso = (P25XAwards.derive(def, ctx, events).qso || []).map(q => [meO, q.peer].sort().join('|')).sort();
  }
  return out;
}
let nVec = 0;
for (const f of fs.readdirSync(path.join(CANON, 'vectors')).filter(x => x.endsWith('.json')).sort()) {
  const v = JSON.parse(read(path.join(CANON, 'vectors', f)).toString('utf8'));
  // the definition comes from Kelly's script form (awards-def.js), as the browser loads it
  const sb = { self: {} }; vm.createContext(sb); vm.runInContext(read(path.join(KJS, 'awards-def.js')).toString('utf8'), sb);
  const def = P25XAwards.load(sb.self.P25XAwardsDef, { sha256 });
  for (const c of v.cases) {
    nVec++;
    t(`vector ${v.name} / ${c.label}`, () => {
      if (v.op === 'peers') { assert.deepStrictEqual(v.cases.map(x => P25XAwards.isPeer(def, x.peer, v.ctx.me, x.trust, v.ctx.aliases).ok), v.cases.map(x => x.ok)); return; }
      const want = Object.assign({}, c.expect);
      if (want.earned) want.earned = want.earned.slice().sort();
      assert.deepStrictEqual(project(def, v, c, c.expect), want);
      if (v.op === 'incremental') {
        const ctx = ctxFor(v, c), all = P25XAwards.evaluate(def, ctx, v.events);
        const sorted = v.events.slice().sort((a, b) => a.t - b.t || String(a.id).localeCompare(String(b.id), 'en'));
        let st = null, last;
        for (const e of sorted) { last = P25XAwards.evaluate(def, ctx, [e], st); st = last.state; }
        assert.deepStrictEqual(last.earned, all.earned);
        assert.deepStrictEqual(last.state, all.state);
      }
    });
  }
}
t('at least the 12 spec vector files ran', () => assert.ok(nVec >= 12, String(nVec)));
t('the definition hash is stable across copies (Kelly = canonical)', () => {
  const a = P25XAwards.load(read(path.join(KJS, newest)).toString('utf8'), { sha256 }), b = P25XAwards.load(read(path.join(CANON, newest)).toString('utf8'), { sha256 });
  assert.strictEqual(a.hash, b.hash);
});

console.log(`awards-shared-test: ${pass} passed, ${fail} failed`);
process.exitCode = fail ? 1 : 0;
