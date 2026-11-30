/* P25X shared awards evaluator (awards-spec.md). Pure UMD, ES2020, no dependencies.
 *   <script>     -> window.P25XAwards          CommonJS -> require()          ESM/Worker -> import X from './awards-eval.js'
 * No Date.now(), no randomness, no DOM, no fetch: the only clock is the event time `t` (ms) and ctx.now (unused by rules).
 * SHA-256 is injected: load(def, {sha256: (utf8String) => hexString}).
 * Same bytes run in the Worker, in Kelly Page and on the gateway. Change a rule through the definition, never here
 * (README.md).
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.P25XAwards = api;
})(typeof self !== 'undefined' ? self : (typeof globalThis !== 'undefined' ? globalThis : this), function () {
  'use strict';

  const RANK = { self: 0, gateway: 1, p25x: 2 };
  const rank = t => (RANK[t] === undefined ? -1 : RANK[t]);
  const DAY = 864e5, HOUR = 36e5, TZ = 10 * HOUR;          // Brisbane, no DST
  const SET_CAP = 1000;                                     // distinct-set cap per award and trust bucket
  const DOW = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  const MEASURES = ['distinctPeers', 'distinct', 'max', 'count', 'exists'];
  const STREAMS = ['qso', 'net', 'round', 'intro', 'welcome', 'twomode', 'mesh.heard', 'mesh.twoway', 'cqhunt',
    'gp.golden', 'tok.handoff', 'bridge.answered'];

  const isoDay = t => new Date(t + TZ).toISOString().slice(0, 10);
  const clone = v => JSON.parse(JSON.stringify(v));
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

  /** Canonical JSON: keys sorted, no whitespace. defHash and ruleHash hash this. */
  function canonical(v) {
    if (v === null || typeof v !== 'object') return JSON.stringify(v);
    if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
    return '{' + Object.keys(v).filter(k => v[k] !== undefined).sort()
      .map(k => JSON.stringify(k) + ':' + canonical(v[k])).join(',') + '}';
  }
  function ruleHashInput(aw) { return canonical({ rule: aw.rule, tiers: aw.tiers.map(t => t.n) }); }

  function deepFreeze(o) {
    if (o && typeof o === 'object' && !Object.isFrozen(o)) { Object.freeze(o); Object.values(o).forEach(deepFreeze); }
    return o;
  }

  // ---- load ------------------------------------------------------------------------------------------------
  function load(defIn, opts) {
    opts = opts || {};
    const d = typeof defIn === 'string' ? JSON.parse(defIn) : clone(defIn);
    delete d.hash;
    const bad = m => { throw new Error('awards definition: ' + m); };
    if (d.defId !== 'p25x-awards') bad('defId');
    if (!Number.isInteger(d.version) || d.version < 1) bad('version');
    if (d.tz !== '+10:00') bad('tz must be +10:00');
    for (const k of ['peer', 'derive']) if (!d[k] || typeof d[k] !== 'object') bad(k);
    if (!Array.isArray(d.tierNames) || !Array.isArray(d.awards)) bad('tierNames/awards');
    const ids = new Set(), themes = new Set();
    for (const a of d.awards) {
      if (ids.has(a.id)) bad('duplicate id ' + a.id);
      ids.add(a.id);
      if (!a.cert || !a.cert.theme) bad(a.id + ': cert.theme');
      if (themes.has(a.cert.theme)) bad(a.id + ': duplicate cert.theme ' + a.cert.theme);
      themes.add(a.cert.theme);
      if (!a.rule || STREAMS.indexOf(a.rule.stream) < 0) bad(a.id + ': unknown stream');
      if (MEASURES.indexOf(a.rule.measure) < 0) bad(a.id + ': unknown measure');
      if (!(a.rule.measure === 'distinctPeers' || a.rule.measure === 'count' || a.rule.measure === 'exists' || a.rule.field)) bad(a.id + ': rule.field');
      if (!(rank(a.verify) >= 0)) bad(a.id + ': verify');
      if (!Array.isArray(a.tiers) || !a.tiers.length) bad(a.id + ': tiers');
      a.tiers.forEach((t, i) => { if (t.t !== i + 1 || (i && !(t.n > a.tiers[i - 1].n))) bad(a.id + ': tiers must be t=1.. with rising n'); });
      if (a.tiers.length > d.tierNames.length) bad(a.id + ': more tiers than tierNames');
    }
    const hash = opts.sha256 ? opts.sha256(canonical(d)) : null;
    if (opts.sha256) {
      for (const a of d.awards) {
        if (a.ruleHash && a.ruleHash !== opts.sha256(ruleHashInput(a))) bad(a.id + ': ruleHash mismatch (rule changed without a new id)');
      }
    }
    d.hash = hash;
    return deepFreeze(d);
  }

  // ---- names, owners, the ham test --------------------------------------------------------------------------
  const CALL_RE = /^[A-Z0-9]{1,3}[0-9][A-Z]{1,4}$/;
  /** Upper case, drop /P /M /QRP-style suffixes (or a VK2/ prefix), drop -n SSIDs. */
  function normCall(s) {
    s = String(s == null ? '' : s).toUpperCase().trim();
    if (!s) return '';
    const parts = s.split('/');
    let best = parts[0];
    if (parts.length > 1) {
      const c = parts.filter(p => CALL_RE.test(p));
      if (c.length) best = c.sort((a, b) => b.length - a.length || cmp(a, b))[0];
    }
    return best.replace(/-\d{1,2}$/, '');
  }
  function ownerOf(aliases, s) {
    const n = normCall(s);
    const a = aliases && aliases[n];
    return a ? normCall(a) : n;
  }
  const radioBase = id => { const s = String(id == null ? '' : id); return s ? '5' + s.slice(1) : ''; };

  const reCache = new WeakMap();
  function repRe(def) {
    let r = reCache.get(def);
    if (!r) { r = new RegExp(def.peer.repeaterPattern); reCache.set(def, r); }
    return r;
  }

  function meInfo(aliases, me) {
    me = me || {};
    const owner = ownerOf(aliases, me.owner || (me.calls && me.calls[0]) || '');
    const owners = new Set(owner ? [owner] : []);
    (me.calls || []).forEach(c => { const o = ownerOf(aliases, c); if (o) owners.add(o); });
    return { owner, owners, radios: new Set((me.radios || []).map(radioBase)), keys: new Set((me.keys || []).map(String)) };
  }

  function peerCheck(def, peer, info, trust, aliases) {
    const no = why => ({ ok: false, why });
    if (!peer || typeof peer !== 'object') return no('no peer information');
    if (peer.cls !== 'station') return no('not a ham station (' + (peer.cls || 'unknown') + ')');
    const call = normCall(peer.call || peer.owner), owner = ownerOf(aliases, peer.owner || peer.call);
    if (!owner) return no('no callsign');
    const P = def.peer;
    if (repRe(def).test(call) || repRe(def).test(owner)) return no('a repeater, not a person');
    if (P.clubCalls.indexOf(call) >= 0 || P.clubCalls.indexOf(owner) >= 0) return no('a club call');
    if (P.notCalls.indexOf(call) >= 0 || P.notCalls.indexOf(owner) >= 0) return no('not a person');
    if (peer.radio != null && P.gatewayIds.indexOf(String(peer.radio)) >= 0) return no('the gateway or test radio id');
    if (peer.self || info.owners.has(owner)) return no('that is you');
    if (peer.key != null && info.keys.has(String(peer.key))) return no('one of your own nodes');
    if (peer.radio != null && info.radios.has(radioBase(peer.radio))) return no('one of your own radios');
    const floor = P.tierFloor[trust] || ['verified'];
    if (floor.indexOf(peer.tier) < 0) return no('not verified enough at ' + trust + ' trust (' + (peer.tier || 'unknown') + ')');
    return { ok: true, why: '' };
  }

  /** The ham test (awards-spec 2.1). me = ctx.me. aliases optional ({CALL: OWNER}). */
  function isPeer(def, peer, me, trust, aliases) {
    return peerCheck(def, peer, meInfo(aliases || {}, me), trust, aliases || {});
  }

  // ---- sessions and QSOs (the single source of truth: def.derive) -----------------------------------------
  function sessionize(def, overs) {
    const gapMs = def.derive.sessionGapS * 1000, by = {};
    for (const o of overs) (by[String(o.g)] = by[String(o.g)] || []).push(o);
    const out = [];
    for (const k of Object.keys(by).sort()) {
      const list = by[k].slice().sort((a, b) => a.t - b.t || cmp(String(a.c), String(b.c)));
      let cur = null;
      for (const o of list) {
        if (cur && o.t - cur.end <= gapMs) { cur.overs.push(o); if (o.end > cur.end) cur.end = o.end; }
        else { cur = { g: o.g, start: o.t, end: o.end, overs: [o] }; out.push(cur); }
      }
    }
    return out.sort((a, b) => a.start - b.start || cmp(String(a.g), String(b.g)));
  }

  function qsosOfSession(def, sess) {
    const D = def.derive, ov = sess.overs, talk = {}, adj = {};
    for (const o of ov) talk[o.o] = (talk[o.o] || 0) + o.dur;
    for (let i = 0; i + 1 < ov.length; i++) {
      const x = ov[i], y = ov[i + 1];
      if (x.o !== y.o && y.t - x.end <= D.replyGapS * 1000) adj[x.o + '>' + y.o] = 1;
    }
    const owners = Object.keys(talk).sort(), out = [];
    for (let i = 0; i < owners.length; i++) {
      for (let j = i + 1; j < owners.length; j++) {
        const a = owners[i], b = owners[j];
        if (!(adj[a + '>' + b] && adj[b + '>' + a])) continue;
        if (talk[a] < D.minTalkS || talk[b] < D.minTalkS) continue;
        const ab = ov.filter(o => o.o === a || o.o === b);
        const fa = ab.find(o => o.o === a), fb = ab.find(o => o.o === b);
        const t = ab[0].t, end = ab.reduce((m, o) => Math.max(m, o.end), 0);
        out.push({
          key: a + '|' + b + '|' + sess.g + '|' + sess.start, a, b, t, end, tg: sess.g, session: sess.start,
          siteA: fa.s, siteB: fb.s, span: (end - t) / 60000,
          overs: { a: ab.filter(o => o.o === a).length, b: ab.filter(o => o.o === b).length },
        });
      }
    }
    return out;
  }

  /** Pure QSO derivation for the Worker's ADIF code. overs = [{t, dur, owner, site, tg, id}] (already filtered to
   *  identified, real stations; t in ms, dur in seconds). Returns QSOs sorted by (t, key):
   *  {key, a, b, t, end, tg, session, siteA, siteB, span (minutes), overs:{a, b}}  with a < b. */
  function findQsos(def, overs) {
    const D = def.derive, list = [];
    (overs || []).forEach((o, i) => {
      const owner = normCall(o.owner || o.call);
      if (!owner || !(o.dur >= D.minOverS) || !(o.t >= 0)) return;
      list.push({ c: o.id != null ? o.id : i, t: o.t, dur: o.dur, end: o.t + o.dur * 1000, o: owner, s: o.site || '', g: o.tg });
    });
    const out = [];
    for (const s of sessionize(def, list)) out.push.apply(out, qsosOfSession(def, s));
    return out.sort((x, y) => x.t - y.t || cmp(x.key, y.key));
  }

  // ---- evaluation ----------------------------------------------------------------------------------------
  function newState() {
    return {
      v: 1, t: -1, seen: [], calls: {}, buf: [], netTalk: {}, pairs: {}, pending: [], cqans: {}, legQ: {}, legM: {},
      void: {}, aggs: {}, earned: {},
    };
  }

  function weekMatch(net, dateMs) { return DOW[net.day] === new Date(dateMs).getUTCDay(); }

  function run(def, ctx, events, prev, opts) {
    ctx = ctx || {};
    const D = def.derive, aliases = ctx.aliases || {}, info = meInfo(aliases, ctx.me), trust = ctx.trust || 'self';
    const st = prev ? clone(prev) : newState();
    const coll = {};                                     // stream -> key -> fact (derive() output)
    const newcomers = {};
    for (const k of Object.keys(ctx.newcomers || {})) newcomers[ownerOf(aliases, k)] = ctx.newcomers[k];
    for (const k of Object.keys(ctx.pairs || {})) {
      const [x, y] = k.split('|'), key = [ownerOf(aliases, x), ownerOf(aliases, y)].sort().join('|');
      if (st.pairs[key] === undefined || ctx.pairs[k] < st.pairs[key]) st.pairs[key] = ctx.pairs[k];
    }

    const awardsByStream = {};
    for (const a of def.awards) if (a.status === 'active') (awardsByStream[a.rule.stream] = awardsByStream[a.rule.stream] || []).push(a);

    function aggOf(id, tr) {
      const m = st.aggs[id] = st.aggs[id] || {};
      return m[tr] = m[tr] || { items: {}, max: null, tiers: {} };
    }
    function feed(f) {
      const c = coll[f.stream] = coll[f.stream] || {};
      if (!c[f.key] || f.t < c[f.key].t) c[f.key] = f;
      for (const a of awardsByStream[f.stream] || []) {
        const r = a.rule;
        if (r.where && !Object.keys(r.where).every(k => f[k] === r.where[k])) continue;
        const ag = aggOf(a.id, f.trust);
        if (r.measure === 'max') {
          const v = Number(f[r.field]);
          if (!(v >= 0)) continue;
          if (ag.max === null || v > ag.max) ag.max = v;
          for (const tier of a.tiers) {
            if (v < tier.n) continue;
            const cur = ag.tiers[tier.n];
            if (!cur || f.t < cur.t || (f.t === cur.t && v > cur.v)) ag.tiers[tier.n] = { t: f.t, v, ref: f.ref || '' };
          }
          continue;
        }
        let k = r.measure === 'distinctPeers' ? f.peer : r.measure === 'distinct' ? f[r.field] : r.measure === 'count' ? f.key : 'x';
        if (k === undefined || k === null || k === '') continue;
        k = String(k);
        if (r.slice) k = k.toUpperCase().slice(0, r.slice);
        const cur = ag.items[k];
        if (cur) { if (f.t < cur.t) { cur.t = f.t; cur.ref = f.ref || ''; } }
        else if (Object.keys(ag.items).length < SET_CAP) ag.items[k] = { t: f.t, ref: f.ref || '' };
      }
    }

    // legs for "Two Worlds" (a P25 QSO and a mesh two-way with the same person within twomodeDays)
    function addLeg(kind, peer, key, t, tr) {
      const mine = (kind === 'q' ? st.legQ : st.legM), other = (kind === 'q' ? st.legM : st.legQ);
      const m = mine[peer] = mine[peer] || {};
      if (!m[key] && Object.keys(m).length < 50) m[key] = { t, tr };
      const me = m[key];
      if (!me) return;
      for (const ok of Object.keys(other[peer] || {})) {
        const o = other[peer][ok];
        if (Math.abs(me.t - o.t) <= D.twomodeDays * DAY) {
          feed({ stream: 'twomode', key: peer, peer, t: Math.max(me.t, o.t), trust: rank(me.tr) <= rank(o.tr) ? me.tr : o.tr, ref: peer });
        }
      }
    }
    function welcome(peer, t, tr) {
      const n = newcomers[peer];
      if (n === undefined || n === null) return;
      if (t - n >= 0 && t - n <= D.welcomeDays * DAY) feed({ stream: 'welcome', key: peer, peer, t, trust: tr, ref: peer });
    }

    // ---- pass over the events in (t, id) order
    const list = (events || []).filter(e => e && typeof e.t === 'number' && isFinite(e.t) && e.kind)
      .sort((a, b) => a.t - b.t || cmp(String(a.id), String(b.id)));
    for (const e of list) if (e.kind === 'gp.void' && e.of != null) st.void[String(e.of)] = 1;
    const seenNow = new Set(st.seen), done = new Set();
    let maxT = st.t;
    const synth = o => ({ owner: o, call: o, tier: 'verified', cls: 'station', self: false, src: 'gateway' });
    const other = (a, b) => { a = ownerOf(aliases, a); b = ownerOf(aliases, b); const ma = info.owners.has(a), mb = info.owners.has(b); return ma && !mb ? b : mb && !ma ? a : null; };
    const peerOK = (p) => peerCheck(def, p, info, trust, aliases).ok;

    for (const e of list) {
      if (e.t < st.t || (e.t === st.t && seenNow.has(String(e.id)))) continue;
      const idk = e.t + '#' + e.id;
      if (done.has(idk)) continue;
      done.add(idk);
      if (e.t > maxT) maxT = e.t;
      switch (e.kind) {
        case 'p25.over': {
          const cid = String(e.call != null ? e.call : e.id);
          if (st.calls[cid] !== undefined) break;                      // one event per call id, never one per logging repeater
          st.calls[cid] = e.t;
          const owner = ownerOf(aliases, (e.peer && e.peer.owner) || e.owner || (e.peer && e.peer.call));
          if (!owner || !(e.dur >= D.minOverS)) break;
          const mine = info.owners.has(owner);
          if (!mine && !(e.peer && peerOK(e.peer))) break;
          const o = { c: cid, t: e.t, dur: e.dur, end: e.t + e.dur * 1000, o: owner, s: e.site || '', g: e.tg };
          st.buf.push(o);
          if (mine) {
            for (const net of ctx.nets || []) {
              if (String(net.talkgroup != null ? net.talkgroup : net.tg) !== String(e.tg)) continue;
              const local = e.t + TZ, m = /^(\d{1,2}):(\d{2})$/.exec(net.time || '');
              if (!m) continue;
              for (const off of [0, -1]) {
                const day0 = Math.floor(local / DAY) * DAY + off * DAY;
                if (!weekMatch(net, day0)) continue;
                const start = day0 + (+m[1]) * HOUR + (+m[2]) * 6e4, end = start + (net.duration_min || D.netDefaultMin) * 6e4;
                if (local < start || local >= end) continue;
                const nk = (net.id || net.name) + '|' + isoDay(start - TZ);
                st.netTalk[nk] = (st.netTalk[nk] || 0) + e.dur;
                if (st.netTalk[nk] >= D.minTalkS) feed({ stream: 'net', key: nk, t: start - TZ, trust, ref: '' });
              }
            }
          }
          break;
        }
        case 'mesh.heard': {
          if (!e.peer || !peerOK(e.peer)) break;
          const p = ownerOf(aliases, e.peer.owner || e.peer.call);
          feed({ stream: 'mesh.heard', key: p, peer: p, t: e.t, trust: 'self', km: Number(e.km) || 0, hops: e.hops, ref: p });
          break;
        }
        case 'mesh.twoway': case 'twoway.confirmed': {
          let p, tr;
          if (e.kind === 'mesh.twoway') {
            if (!e.peer || !peerOK(e.peer)) break;
            if (D.twoway.hows.indexOf(e.how) < 0) break;               // passive path-updated and unknown proofs: nothing
            if (e.how === 'chan-reply' && (e.matches !== D.twoway.chanReplyMatches || trust !== 'self')) break;
            p = ownerOf(aliases, e.peer.owner || e.peer.call); tr = 'self';
          } else {
            p = other(e.a, e.b);
            if (!p || !peerOK(synth(p))) break;
            tr = 'gateway';
          }
          const grid = e.grid ? String(e.grid).toUpperCase() : undefined;
          feed({ stream: 'mesh.twoway', key: p + '|' + e.t, peer: p, t: e.t, trust: tr, how: e.how, grid, km: Number(e.km) || 0, ref: p });
          addLeg('m', p, e.kind + '|' + e.id, e.t, tr);
          welcome(p, e.t, tr);
          if (e.kind === 'mesh.twoway') {
            for (const cT of st.cqans[p] || []) {
              if (e.t - cT >= 0 && e.t - cT <= D.cqHunterHours * HOUR) { feed({ stream: 'cqhunt', key: p, peer: p, t: e.t, trust: 'self', ref: p }); break; }
            }
          }
          break;
        }
        case 'mesh.cqans': {
          if (!e.peer || !peerOK(e.peer) || typeof e.cqT !== 'number') break;
          const p = ownerOf(aliases, e.peer.owner || e.peer.call), arr = st.cqans[p] = st.cqans[p] || [];
          if (arr.indexOf(e.cqT) < 0 && arr.length < 20) arr.push(e.cqT);
          break;
        }
        case 'gp.golden': {
          if (st.void[String(e.id)]) break;
          const p = ownerOf(aliases, e.a) === ownerOf(aliases, e.b) ? null : other(e.a, e.b);
          if (!p || !peerOK(synth(p))) break;
          feed({ stream: 'gp.golden', key: String(e.id) + '|' + p, peer: p, t: e.t, trust: 'gateway', km: Number(e.km) || 0, ref: p });
          addLeg('m', p, 'gp|' + e.id, e.t, 'gateway');
          break;
        }
        case 'tok.handoff': {
          const f = ownerOf(aliases, e.fromOwner), t = ownerOf(aliases, e.toOwner);
          if (f === t) break;
          const dir = info.owners.has(t) ? 'in' : info.owners.has(f) ? 'out' : null;
          const p = dir === 'in' ? f : dir === 'out' ? t : null;
          if (!p || !peerOK(synth(p))) break;
          feed({ stream: 'tok.handoff', key: String(e.id), peer: p, t: e.t, trust: 'gateway', dir, km: Number(e.km) || 0, ref: p });
          break;
        }
        case 'bridge.answered': {
          const p = other(e.a, e.b);
          if (!p || !peerOK(synth(p))) break;
          feed({ stream: 'bridge.answered', key: String(e.id), peer: p, t: e.t, trust: 'gateway', ref: p });
          break;
        }
        default: break;                                                   // unknown kinds are ignored
      }
    }
    if (maxT > st.t) { st.t = maxT; st.seen = []; }
    for (const e of list) if (e.t === st.t) st.seen.push(String(e.id));
    st.seen = Array.from(new Set(st.seen)).sort();

    // ---- derived streams from the buffered overs
    const sessions = sessionize(def, st.buf);
    const sessQ = sessions.map(s => qsosOfSession(def, s));
    for (const qs of sessQ) for (const q of qs) {
      if (st.pairs[q.a + '|' + q.b] === undefined || q.t < st.pairs[q.a + '|' + q.b]) st.pairs[q.a + '|' + q.b] = q.t;
    }
    sessions.forEach((s, si) => {
      const present = Array.from(new Set(s.overs.map(o => o.o))).sort();
      for (const q of sessQ[si]) {
        if (!info.owners.has(q.a) && !info.owners.has(q.b)) continue;
        const meIsA = info.owners.has(q.a), p = meIsA ? q.b : q.a;
        const mySite = meIsA ? q.siteA : q.siteB, peerSite = meIsA ? q.siteB : q.siteA;
        feed({
          stream: 'qso', key: q.key, peer: p, t: q.t, trust, ref: p, tg: q.tg, span: q.span, mySite, peerSite,
          cross: mySite !== peerSite && mySite !== D.hubSite && peerSite !== D.hubSite,
          listedTg: D.talkgroups.indexOf(q.tg) >= 0, day: isoDay(q.t),
        });
        addLeg('q', p, q.key, q.t, trust);
        welcome(p, q.t, trust);
      }
      if (!present.some(o => info.owners.has(o))) return;
      // round table: roundMin owners with >= 2 overs and >= minTalkS inside any roundWindowMin window of the session
      for (const w of s.overs) {
        const inWin = s.overs.filter(o => o.t >= w.t && o.t <= w.t + D.roundWindowMin * 6e4);
        const per = {};
        for (const o of inWin) { const r = per[o.o] = per[o.o] || { n: 0, s: 0 }; r.n++; r.s += o.dur; }
        const ok = Object.keys(per).filter(k => per[k].n >= 2 && per[k].s >= D.minTalkS);
        if (ok.length >= D.roundMin && ok.some(k => info.owners.has(k))) {
          feed({ stream: 'round', key: s.g + '|' + s.start, t: s.start, trust, ref: '' });
          break;
        }
      }
      // introduction candidates
      const meO = info.owner, firstWith = p => st.pairs[[meO, p].sort().join('|')];
      const others = present.filter(o => !info.owners.has(o));
      for (let i = 0; i < others.length; i++) for (let j = i + 1; j < others.length; j++) {
        const A = others[i], B = others[j];
        const fa = firstWith(A), fb = firstWith(B), ab = st.pairs[A + '|' + B];
        if (fa === undefined || fb === undefined || !(fa < s.start && fb < s.start)) continue;
        if (ab !== undefined && ab < s.start) continue;
        const pk = A + '|' + B + '|' + s.g + '|' + s.start;
        const ex = st.pending.find(p => p.k === pk);
        if (ex) ex.end = Math.max(ex.end, s.end); else st.pending.push({ k: pk, a: A, b: B, start: s.start, end: s.end });
      }
    });
    st.pending = st.pending.filter(p => {
      const ab = st.pairs[p.a + '|' + p.b];
      if (ab !== undefined && ab >= p.start && ab <= p.end + D.introDays * DAY) {
        feed({ stream: 'intro', key: p.a + '|' + p.b, pair: p.a + '|' + p.b, peer: p.a + '|' + p.b, t: ab, trust, ref: p.a + ' ' + p.b });
        return false;
      }
      return !(ab !== undefined && ab < p.start) && st.t <= p.end + D.introDays * DAY;
    });

    const derived = opts && opts.derive ? { over: st.buf.slice(), session: sessions.map(s => ({ g: s.g, start: s.start, end: s.end, n: s.overs.length })) } : null;

    // ---- trim: closed sessions are finished (their facts are in the aggregates)
    if (!(opts && opts.derive)) {
      const closedBefore = st.t - D.sessionGapS * 1000;
      const keep = new Set();
      sessions.forEach(s => { if (s.end >= closedBefore) s.overs.forEach(o => keep.add(o)); });
      st.buf = st.buf.filter(o => keep.has(o)).sort((a, b) => a.t - b.t || cmp(a.c, b.c));
      for (const k of Object.keys(st.calls)) if (st.calls[k] < st.t - 6 * HOUR) delete st.calls[k];
      for (const k of Object.keys(st.netTalk)) if (st.netTalk[k] >= D.minTalkS && k.split('|').pop() < isoDay(st.t - 3 * DAY)) delete st.netTalk[k];
    } else st.buf.sort((a, b) => a.t - b.t || cmp(a.c, b.c));

    // ---- earned records and progress
    const added = [];
    const prog = {};
    for (const a of def.awards) {
      if (a.status !== 'active') continue;
      const buckets = st.aggs[a.id] || {};
      const val = ag => (a.rule.measure === 'max' ? (ag.max || 0) : Object.keys(ag.items).length);
      let best = 0;
      for (const tr of Object.keys(buckets)) best = Math.max(best, val(buckets[tr]));
      let top = 0;
      for (const tier of a.tiers) {
        let pick = null;
        for (const tr of Object.keys(buckets).sort()) {
          if (rank(tr) < rank(a.verify)) continue;
          const ag = buckets[tr];
          if (val(ag) < tier.n) continue;
          if (pick && rank(pick.tr) >= rank(tr)) continue;
          let at, ev;
          if (a.rule.measure === 'max') {
            const x = ag.tiers[tier.n];
            at = x.t; ev = { [a.rule.unit === 'min' ? 'n' : 'km']: x.v, ref: x.ref ? [x.ref] : [] };
          } else {
            const its = Object.keys(ag.items).map(k => ({ k, t: ag.items[k].t, ref: ag.items[k].ref }))
              .sort((x, y) => x.t - y.t || cmp(x.k, y.k)).slice(0, tier.n);
            at = its[tier.n - 1].t;
            const refs = [];
            its.forEach(i => { if (i.ref && refs.indexOf(i.ref) < 0 && refs.length < 3) refs.push(i.ref); });
            ev = { n: tier.n, ref: a.rule.measure === 'distinctPeers' ? refs : [] };
          }
          pick = { tr, at, ev };
        }
        const key = a.id + '|' + tier.t, old = st.earned[key];
        if (pick && (!old || rank(pick.tr) > rank(old.trust))) {
          const rec = { award: a.id, tier: tier.t, at: pick.at, defVersion: def.version, awardV: a.v, defHash: def.hash, trust: pick.tr, evidence: pick.ev };
          st.earned[key] = rec; added.push(rec);
        }
        if (st.earned[key]) top = tier.t;
      }
      const nx = a.tiers.find(t => t.t === top + 1);
      prog[a.id] = { tier: top, now: best, next: nx ? nx.n : null };
    }
    const earned = Object.values(st.earned).sort((x, y) => x.at - y.at || cmp(x.award, y.award) || x.tier - y.tier);
    const facts = {};
    for (const s of Object.keys(coll)) facts[s] = Object.values(coll[s]).sort((x, y) => x.t - y.t || cmp(x.key, y.key));
    return { earned, added, progress: prog, state: st, facts, derived };
  }

  function evaluate(def, ctx, events, prevState) {
    const r = run(def, ctx, events, prevState, null);
    return { earned: r.earned, added: r.added, progress: r.progress, state: r.state };
  }

  /** Derived streams for one viewer (ctx.me): {over, session, qso, net, round, intro, welcome, twomode, ...}. */
  function derive(def, ctx, events) {
    const r = run(def, ctx, events, null, { derive: true });
    return Object.assign({ over: r.derived.over, session: r.derived.session }, r.facts);
  }

  // ---- Kelly season-2 migration (awards-spec 5.2): data in def.migrations.kellyS2 ------------------------
  function migrateKellyS2(def, meshQuest2) {
    const M = (def.migrations || {}).kellyS2;
    const badges = (meshQuest2 && meshQuest2.badges) || {};
    if (!M) return [];
    const best = {};
    for (const id of Object.keys(badges).sort()) {
      const m = M.map[id];
      if (!m) continue;
      const aw = def.awards.find(a => a.id === m[0]);
      if (!aw || !aw.tiers.some(t => t.t === m[1])) continue;
      const at = Number(badges[id]) || 0, k = m[0] + '|' + m[1];
      if (!best[k] || at < best[k].at) {
        best[k] = { award: m[0], tier: m[1], at, defVersion: def.version, awardV: aw.v, defHash: def.hash, trust: 'self', evidence: { n: aw.tiers.find(t => t.t === m[1]).n, ref: ['s2:' + id] } };
      }
    }
    return Object.values(best).sort((x, y) => x.at - y.at || cmp(x.award, y.award) || x.tier - y.tier);
  }

  /** Season-2 badges that stay "classic" (shown as Golden Handshake (season 2) etc., no shared award). */
  function classicS2(def, meshQuest2) {
    const M = (def.migrations || {}).kellyS2, badges = (meshQuest2 && meshQuest2.badges) || {};
    return M ? M.classic.filter(id => badges[id] !== undefined).map(id => ({ badge: id, at: Number(badges[id]) || 0 })) : [];
  }

  return { load, isPeer, derive, evaluate, migrateKellyS2, classicS2, findQsos, canonical, ruleHashInput, normCall, ownerOf, radioBase, newState, RANK };
});
