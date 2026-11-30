/* Kelly Page -- the Golden Call (LoRa Mesh page; docs/site-v2/awards-spec.md section 3.5, 2026-11-08).
 * The Golden Packet's two-way proof WITHOUT swapping contacts: the P25X gateway checks it from P25 radio IDs and one-time
 * codes that cross the LoRa mesh. Loaded before meshgold.js, which owns the card (#mg-card) and calls in here.
 *
 *   1. Arm     [Start a Golden Call]  KF {op:'gp', a:'arm', lat, lon} -> the gateway returns nA (4 characters, 10 min).
 *   2. Call    [Send the call]        one flood text on the hashtag channel #p25x-gold:  GP nA de CALLA   (a click, never automatic)
 *   3. Heard   another Kelly sees the call, reports it (KF a:'heard', its position, hops, SNR) and gets nB back
 *   4. QSL     [Send QSL]             B's click:  QSL nA nB de CALLB  on #p25x-gold
 *   5. Back    A's Kelly sees the QSL and reports it (KF a:'qsl') -> the gateway scores both ends (Golden Packet, 20 km credited)
 * Reports to the gateway (steps 3 and 5) are automatic and tiny (one SHORT frame); the airtime on the mesh is only ever the
 * two texts above, both started by a person. The gateway decides everything: who is a ham (their radio ID), the same-owner
 * refusal, the caps (6 a day, one per 30 min), the km credited. Kelly only shows the answers. The channel must be added in
 * Channels first (a typed #p25x-gold; nothing is added without a click).
 *
 * window.KellyGoldenCall(k) -> { arm, sendCall, sendQsl, channelText, gatewayReply, kfEvent, ownsXid, html, sig, act, state }
 * k: { esc, toast, myPos(), myCall(), myNum(), online(), isDemo(), driver(), chanIndex(name) -> slot or -1,
 *      sendChannel(slot, text) -> msg|null, kfRequest(req, why) -> xid, redraw(), addEvent(kind, text), F(fn, ...args), now? } */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.KellyGoldenCall = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const CH = '#p25x-gold', GP_RE = /\bGP ([A-Z2-7]{4})\b/, QSL_RE = /\bQSL ([A-Z2-7]{4}) ([A-Z2-7]{4})\b/;
  const TTL_MS = 10 * 60000, HEARD_MAX = 20, REPORT_GAP_MS = 20000;

  return function create(k) {
    const now = k.now || (() => Date.now());
    const s = { armed: null, replies: {}, heard: {}, asks: new Map(), log: [], lastReport: 0, golden: null };
    const asking = a => [...s.asks.values()].some(x => x.a === a);
    const note = text => { s.log.unshift({ t: now(), text }); s.log.splice(12); k.addEvent && k.addEvent('network', `Golden Call: ${text}`); };
    const live = o => o && o.exp > now();
    const call = () => String(k.myCall() || '').toUpperCase();
    const fail = (title, why) => { k.toast && k.toast('🥇', title, why || '', 'bad'); };

    async function ask(req, why, tag) {
      let xid = null;
      try { xid = await k.kfRequest(req, why); } catch { xid = null; }
      if (xid) s.asks.set(xid, Object.assign({ xid, at: now(), a: req.a }, tag || {}));
      else fail('Not sent', 'no P25 radio connected');
      k.redraw();
      return xid;
    }
    async function arm() {
      if (k.isDemo()) return fail('Not in a demo', 'a Golden Call needs a real node and a P25 radio');
      if (!k.online() || !k.driver()) return fail('Connect your MeshCore node first');
      if (!call()) return fail('Kelly needs your callsign first', 'Admin > your callsign');
      const p = k.myPos(); if (!p) return fail('Kelly needs your position first', 'GPS > Fixed position, or a fix on your node');
      if (k.chanIndex(CH) < 0) return fail(`Add ${CH} to your node first`, 'Channels card > type #p25x-gold > Add');
      await ask({ op: 'gp', a: 'arm', lat: +p.lat.toFixed(4), lon: +p.lon.toFixed(4) }, 'asking the P25X gateway for a Golden Call code');
    }
    async function sendCall() {
      const a = s.armed; if (!live(a)) return fail('That Golden Call has run out', 'Start a new one');
      const i = k.chanIndex(CH); if (i < 0) return fail(`Add ${CH} to your node first`);
      const m = await k.sendChannel(i, `GP ${a.nA} de ${call()}`);
      if (m) { a.sentAt = now(); note(`called on ${CH}: GP ${a.nA}`); } else fail('The node refused it');
      k.redraw();
    }
    async function sendQsl(nA) {
      const r = s.replies[nA]; if (!live(r)) return fail('That reply code has run out', 'It lasts 10 minutes');
      const i = k.chanIndex(CH); if (i < 0) return fail(`Add ${CH} to your node first`);
      const m = await k.sendChannel(i, `QSL ${nA} ${r.nB} de ${call()}`);
      if (m) { r.sentAt = now(); note(`QSL sent to ${r.from || 'them'}: ${nA} ${r.nB}`); } else fail('The node refused it');
      k.redraw();
    }

    // a text on the hashtag channel (mesh.js receiveText): a call to report (B), or the QSL for our call (A). True when it was one.
    function channelText(msg, chName) {
      if (!msg || String(chName || '').toLowerCase() !== CH || (k.myNum && msg.from === k.myNum()) || k.isDemo()) return false;
      const text = String(msg.text || '');
      const q = QSL_RE.exec(text);
      if (q) {
        const a = s.armed;
        if (!a || a.nA !== q[1] || now() > a.at + 2 * TTL_MS || a.qsl[q[2]]) return true;
        a.qsl[q[2]] = now();
        note(`heard a QSL for our call (${q[1]}) -- telling the gateway`);
        ask({ op: 'gp', a: 'qsl', nA: q[1], nB: q[2], hops: Number.isFinite(msg.hops) ? msg.hops : undefined }, 'confirming the Golden Call with the P25X gateway', { nA: q[1] });
        return true;
      }
      const g = GP_RE.exec(text);
      if (g) {
        const nA = g[1];
        if (s.armed && s.armed.nA === nA) return true;                       // our own call coming back
        if (s.heard[nA] || Object.keys(s.heard).length >= HEARD_MAX || now() - s.lastReport < REPORT_GAP_MS || asking('heard')) return true;
        const p = k.myPos(); if (!p || !k.online()) return true;
        s.heard[nA] = { at: now(), from: (/ de ([A-Z0-9/]{3,10})/i.exec(text) || [])[1] || '' };
        s.lastReport = now();
        note(`heard a Golden Call ${nA}${s.heard[nA].from ? ` from ${s.heard[nA].from}` : ''} -- telling the gateway`);
        ask({ op: 'gp', a: 'heard', nA, hops: Number.isFinite(msg.hops) ? msg.hops : undefined, snr: Number.isFinite(msg.snr) ? Math.round(msg.snr) : undefined, lat: +p.lat.toFixed(4), lon: +p.lon.toFixed(4) },
          'telling the P25X gateway you heard a Golden Call', { nA });
        return true;
      }
      return false;
    }

    // {app: 'gp', a, ok, ...}
    function gatewayReply(j) {
      let a = null;   // the oldest outstanding ask of this step takes the answer (the gateway answers in order)
      for (const [xid, x] of s.asks) if (x.a === j.a) { a = x; s.asks.delete(xid); break; }
      if (j.a === 'arm') {
        if (!j.ok) { note(`not armed: ${j.error}`); fail('No Golden Call', j.error); }
        else { s.armed = { nA: j.nA, at: now(), exp: now() + (j.ttl || 600) * 1000, qsl: {} }; note(`armed: ${j.nA} for 10 minutes -- press Send the call`); }
      } else if (j.a === 'heard') {
        if (!j.ok) { note(`the gateway says no: ${j.error}`); if (a) delete s.heard[a.nA]; }
        else if (a) { s.replies[a.nA] = { nB: j.nB, exp: now() + (j.ttl || 600) * 1000, from: (s.heard[a.nA] || {}).from || j.from || '' }; note(`reply code ${j.nB} -- press Send QSL within 10 minutes`); }
      } else if (j.a === 'qsl') {
        if (!j.ok) { note(`not confirmed: ${j.error}`); fail('Golden Call not confirmed', j.error); }
        else if (j.golden) {
          s.golden = { km: j.km, with: j.with, at: now() }; note(`GOLDEN with ${j.with}: ${j.km} km credited`);
          if (k.F) k.F('goldenCall', { km: j.km, with: j.with, hops: j.hops, id: j.id });
        } else if (j.duplicate) note('already counted today for this pair');
        else if (j.flagged) note(j.error || 'flagged, not scored');
        else note(`two-way with ${j.with || 'them'}, ${j.km != null ? j.km + ' km credited' : 'no distance'} -- under 20 km, not golden`);
      }
      k.redraw();
    }
    const ownsXid = xid => s.asks.has(xid);
    function kfEvent(e) {
      const a = e.t && s.asks.get(e.t.xid); if (!a) return;
      if (e.kind === 'tx-failed') { s.asks.delete(e.t.xid); if (a.a === 'heard' && a.nA) delete s.heard[a.nA]; note('no answer from the P25X gateway'); }
      k.redraw();
    }

    const sig = () => JSON.stringify([s.armed && [s.armed.nA, !!s.armed.sentAt, live(s.armed)], Object.entries(s.replies).map(([n, r]) => [n, r.nB, !!r.sentAt, live(r)]), s.asks.size, s.log.length, s.golden && s.golden.at, k.chanIndex(CH)]);
    function html() {
      const esc = k.esc, have = k.chanIndex(CH) >= 0;
      let h = `<div class="mg-gc"><div class="mg-head"><span class="mg-coin">🥇</span><b>Golden Call</b><span class="dim small">a long two-way, no contacts needed -- the gateway checks it</span></div>`;
      h += '<p class="small dim">Call on the hashtag channel ' + `<code>${CH}</code>` + '. A ham 20 km or more away who hears you replies; the P25X gateway confirms both radios and credits you both. Two short texts of airtime, each started by a click.</p>';
      if (!have) h += `<p class="small">${esc(CH)} isn't on your node yet. <button class="btn ghost small" data-gc="chan">Add ${esc(CH)}</button></p>`;
      const a = s.armed;
      if (live(a)) h += `<div class="row gap wrap"><span>Your call code: <b class="mono">${esc(a.nA)}</b></span><button class="btn primary" data-gc="send"${have && k.online() ? '' : ' disabled'}>${a.sentAt ? '📣 Send it again' : '📣 Send the call'}</button></div>`;
      else h += `<div class="row gap wrap"><button class="btn primary" data-gc="arm"${k.online() && !asking('arm') ? '' : ' disabled'}>${asking('arm') ? 'Asking the gateway…' : '🥇 Start a Golden Call'}</button></div>`;
      for (const [nA, r] of Object.entries(s.replies)) {
        if (!live(r)) continue;
        h += `<div class="row gap wrap"><span>Heard ${r.from ? esc(r.from) : 'a station'} calling (${esc(nA)}).</span><button class="btn primary" data-gc="qsl" data-n="${esc(nA)}">${r.sentAt ? '✔ QSL sent -- send again' : '✔ Send QSL'}</button></div>`;
      }
      if (s.golden) h += `<p class="good">🥇 Golden with <b>${esc(s.golden.with)}</b>: ${esc(String(s.golden.km))} km credited. Check <i>Get my P25 awards</i> in Mesh Quest > Trophies in a few minutes.</p>`;
      if (s.log.length) h += `<ul class="small dim">${s.log.slice(0, 5).map(x => `<li>${esc(x.text)}</li>`).join('')}</ul>`;
      return h + '</div>';
    }
    function act(name, arg) {
      if (name === 'arm') return arm();
      if (name === 'send') return sendCall();
      if (name === 'qsl') return sendQsl(arg);
      if (name === 'chan') { try { if (root.kellyChannelImport) root.kellyChannelImport(CH); } catch { /* */ } }
    }
    return { arm, sendCall, sendQsl, channelText, gatewayReply, kfEvent, ownsXid, html, sig, act, state: s };
  };
});
