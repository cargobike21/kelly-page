/* Kelly Page -- the shared awards, Kelly's side (docs/site-v2/awards-spec.md; p25x-app/contracts/awards/).
 * Pure UMD (browser + Node; tests/awards-kelly-test.js). Loads AFTER awards-def.js + awards-eval.js (P25XAwardsDef,
 * P25XAwards) and mcdecode.js (sha256). Earning goes through the ONE shared evaluator: this file only turns Kelly's
 * mesh events into evaluator events, keeps the result in the store 'p25xAwards1' and merges what the gateway sends.
 *
 *   KellyAwardsShared.create({ store, now?, me(), keys?(), newcomers?(), onEarned?(rec, award), demo?() }) -> sh
 *   sh.feed(kind, fields)   kind = 'mesh.heard' | 'mesh.twoway' | 'mesh.cqans' | ... ; fields as awards-spec 2.2
 *                           (peer = the HamStatus). Returns the newly earned records ([] when none).
 *   sh.earned()             every record we know of (local self-trust + the gateway's), one per award+tier, highest trust
 *   sh.view(group?)         [{id, name, desc, group, verify, tiers:[{t,n,name,got,at,trust}], tier, trust, now, next}]
 *   sh.migrate(meshQuest2)  the first-run season-2 -> v1 migration (data in the definition); returns the new records
 *   sh.classicS2(meshQuest2) ids of season-2 badges that become "classic"
 *   sh.mergeGateway(reply)  reply of KF op `awards`: {call, earned:[...], at?}; only p25x / gateway trust records stick
 *   sh.mergeRemote(data)    a copy of p25xAwards1 from another of your Kellys (union of records)
 *   sh.xpFor(rec)           the XP a new record is worth in Mesh Quest
 *
 * Store p25xAwards1 (synced to the bridge by statesync.js): { v:1, defHash, earned:{'award|tier': rec}, gw:{at, call,
 * earned:{...}}, mig: ms }. The evaluator's own state (sets, watermarks) is LOCAL ONLY in 'p25xAwards1State': merging
 * two states with the sync rule would corrupt them, and the records are the part that must travel.
 * A demo (demo() true) never touches the store. Trust: everything computed here is `self`. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.KellyAwardsShared = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const KEY = 'p25xAwards1', STATE_KEY = 'p25xAwards1State';
  const RANK = { self: 0, gateway: 1, p25x: 2 };
  const rank = t => (RANK[t] === undefined ? -1 : RANK[t]);
  // Mesh Quest XP per (award, tier) -- what the season-2 trophy that became this tier was worth
  const XP = {
    'mesh.spotter': [40, 20, 60, 150], 'mesh.dx': [30, 60, 120, 250, 500], 'mesh.contact': [30, 60, 120, 300, 600],
    'mesh.cqhunter': [20, 80], 'mesh.grids': [50, 120, 200], 'cross.welcome': [40, 150, 300], 'gold.holder': [150, 300],
    'gold.giver': [75, 150, 300], 'gold.packet': [60, 120, 250, 500], 'cross.twoworlds': [60, 150, 300], 'cross.bridge': [40, 100],
  };
  // the evaluator's `how` for each Handshake proof meshfun.js uses (PROOFS keys)
  const HOW = { message: 'dm', ack: 'ack', reverse: 'path-return', 'path-return': 'path-return', discover: 'discover', dm: 'dm',
    'chan-reply': 'chan-reply', 'gp-qsl': 'gp-qsl', token: 'token' };
  const clone = v => JSON.parse(JSON.stringify(v));
  const hex = u8 => Array.from(u8).map(b => b.toString(16).padStart(2, '0')).join('');

  function sha256Hex() {
    try {
      const D = (typeof self !== 'undefined' && self.KellyMcDecode) || (typeof globalThis !== 'undefined' && globalThis.KellyMcDecode) || null;
      if (D && D.sha256) return s => hex(D.sha256(new TextEncoder().encode(s)));
    } catch { /* */ }
    try { const c = typeof require === 'function' ? require('crypto') : null; if (c) return s => c.createHash('sha256').update(s, 'utf8').digest('hex'); } catch { /* */ }
    return null;
  }

  function create(o) {
    o = o || {};
    const PA = o.P25XAwards || (typeof self !== 'undefined' && self.P25XAwards) || (typeof globalThis !== 'undefined' && globalThis.P25XAwards);
    const defIn = o.def || (typeof self !== 'undefined' && self.P25XAwardsDef) || (typeof globalThis !== 'undefined' && globalThis.P25XAwardsDef);
    const now = typeof o.now === 'function' ? o.now : () => Date.now();
    const store = o.store || { get: (k, d) => d, set() {} };
    let def = null;
    try { if (PA && defIn) def = PA.load(defIn, { sha256: o.sha256 || sha256Hex() }); } catch (e) { def = null; }
    const off = !def;   // the evaluator or the definition did not load: nothing earns, nothing breaks
    const isDemo = () => { try { return !!(o.demo && o.demo()); } catch { return false; } };

    const load = (k, d) => { try { const v = store.get(k, null); return v && typeof v === 'object' ? v : d; } catch { return d; } };
    let data = load(KEY, null) || { v: 1, earned: {}, gw: null, mig: 0 };
    data.earned = data.earned || {};
    let state = load(STATE_KEY, null);
    if (state && data.defHash && def && data.defHash !== def.hash) state = null;   // a new definition: start the sets again, keep the records
    let demoData = null, demoState = null, seq = 0, lastT = 0;
    const D = () => (isDemo() ? (demoData = demoData || { v: 1, earned: {}, gw: null, mig: 1 }) : data);
    let saveT = null;
    function save() {
      if (isDemo() || off) return;
      data.defHash = def.hash;
      try { store.set(KEY, data); } catch { /* full: memory only */ }
      try { store.set(STATE_KEY, state); } catch { /* */ }
    }
    const saveSoon = () => { if (isDemo()) return; if (typeof setTimeout === 'function') { clearTimeout(saveT); saveT = setTimeout(save, 1500); } else save(); };

    function ctx() {
      const me = (o.me && o.me()) || {};
      const calls = (me.calls || (me.owner ? [me.owner] : [])).filter(Boolean);
      return { now: now(), me: { owner: me.owner || calls[0] || '', calls, radios: me.radios || [], keys: (o.keys && o.keys()) || me.keys || [] },
        aliases: me.aliases || {}, nets: [], newcomers: (o.newcomers && o.newcomers()) || {}, trust: 'self' };
    }
    const awardOf = id => (def ? def.awards.find(a => a.id === id) : null);

    function put(rec) {
      const d = D(), k = rec.award + '|' + rec.tier, old = d.earned[k];
      if (old && rank(old.trust) >= rank(rec.trust)) return false;
      d.earned[k] = rec; return true;
    }
    function feed(kind, fields) {
      if (off || !kind) return [];
      const t = Math.max(now(), lastT + 0);   // events are ordered by (t, id): the id breaks ties
      lastT = t;
      const ev = Object.assign({}, fields || {}, { kind, t: (fields && fields.t) || t, id: t.toString(36) + '.' + (++seq) });
      let r;
      try {
        const st = isDemo() ? demoState : state;
        r = PA.evaluate(def, ctx(), [ev], st || undefined);
      } catch (e) { return []; }
      if (isDemo()) demoState = r.state; else state = r.state;
      const out = [];
      for (const rec of r.added) {
        if (put(rec)) {
          out.push(rec);
          if (o.onEarned) { try { o.onEarned(rec, awardOf(rec.award), isDemo()); } catch { /* */ } }
        }
      }
      saveSoon();
      return out;
    }
    function progress() {
      if (off) return {};
      try { return PA.evaluate(def, ctx(), [], isDemo() ? demoState || undefined : state || undefined).progress; } catch { return {}; }
    }
    function earned() {
      const m = {};
      const add = r => { if (!r || !r.award) return; const k = r.award + '|' + r.tier; if (!m[k] || rank(r.trust) > rank(m[k].trust)) m[k] = r; };
      const d = D();
      Object.values(d.earned || {}).forEach(add);
      if (d.gw && d.gw.earned) Object.values(d.gw.earned).forEach(add);
      return Object.values(m).sort((a, b) => a.at - b.at || (a.award < b.award ? -1 : 1) || a.tier - b.tier);
    }
    function view(group) {
      if (off) return [];
      const have = {}; earned().forEach(r => { have[r.award + '|' + r.tier] = r; });
      const pr = progress(), gp = (D().gw && D().gw.progress) || {};
      return def.awards.filter(a => a.status === 'active' && (!group || a.group === group)).map(a => {
        const tiers = a.tiers.map(t => { const r = have[a.id + '|' + t.t]; return { t: t.t, n: t.n, name: def.tierNames[t.t - 1], got: !!r, at: r ? r.at : 0, trust: r ? r.trust : null }; });
        const top = tiers.filter(x => x.got).pop(), p = pr[a.id] || {}, g = gp[a.id] || {};
        const now_ = Math.max(p.now || 0, g.now || 0);
        const topT = Math.max(top ? top.t : 0, p.tier || 0, g.tier || 0);
        const nx = a.tiers.find(t => t.t === topT + 1);
        return { id: a.id, name: a.name, desc: a.desc, group: a.group, verify: a.verify, tiers, tier: top ? top.t : 0, trust: top ? top.trust : null, now: now_, next: nx ? nx.n : null };
      });
    }
    function migrate(mq2) {
      if (off || isDemo() || !mq2) return [];
      if (data.mig) return [];
      const recs = PA.migrateKellyS2(def, mq2), add = [];
      for (const r of recs) if (put(r)) add.push(r);
      data.mig = now();
      save();
      return add;
    }
    const classicS2 = mq2 => (off ? [] : PA.classicS2(def, mq2));
    function mergeGateway(reply) {
      if (off || isDemo() || !reply || typeof reply !== 'object' || !Array.isArray(reply.earned)) return 0;
      const gw = { at: Number(reply.at) || now(), call: String(reply.call || '').toUpperCase(), earned: {}, progress: reply.progress && typeof reply.progress === 'object' ? reply.progress : {} };
      let n = 0;
      for (const r of reply.earned.slice(0, 400)) {
        if (!r || !awardOf(r.award) || !(rank(r.trust) >= 1) || !Number.isInteger(r.tier)) continue;   // a gateway can't hand out self-trust records
        gw.earned[r.award + '|' + r.tier] = { award: r.award, tier: r.tier, at: Number(r.at) || 0, defVersion: r.defVersion, awardV: r.awardV, defHash: r.defHash, trust: r.trust, evidence: r.evidence || {} };
        n++;
      }
      data.gw = gw; save(); return n;
    }
    function mergeRemote(rem) {
      if (off || isDemo() || !rem || typeof rem !== 'object') return 0;
      let n = 0;
      for (const r of Object.values(rem.earned || {})) if (r && awardOf(r.award) && put(r)) n++;
      if (n) saveSoon();
      return n;
    }
    function xpFor(rec) {
      const x = XP[rec.award]; return (x && x[rec.tier - 1]) || 25 * rec.tier;
    }
    return { feed, earned, view, migrate, classicS2, mergeGateway, mergeRemote, xpFor, progress, flush: save, def: () => def, ok: () => !off, data: () => D() };
  }
  return { create, HOW, KEY, STATE_KEY, XP };
});
