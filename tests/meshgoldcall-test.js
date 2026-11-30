// The Golden Call client (js/meshgoldcall.js): arm -> call text -> hear -> report -> QSL text -> confirm. A fake k, no radio.
//   node kelly-page/tests/meshgoldcall-test.js
'use strict';
const path = require('path'), create = require(path.join(__dirname, '..', 'js', 'meshgoldcall.js'));
let pass = 0, fail = 0; const tick = () => new Promise(r => setImmediate(r));
const t = (n, ok, x) => { if (ok) pass++; else { fail++; console.log('FAIL', n, x === undefined ? '' : JSON.stringify(x)); } };

function mk(o) {
  o = o || {};
  const sent = [], reqs = [], toasts = [], F = [];
  let xid = 0, clock = 1e12;
  const k = { esc: s => String(s), toast: (...a) => toasts.push(a), myPos: () => (o.nopos ? null : { lat: -27.5, lon: 152.9 }), myCall: () => 'VK4AAA', myNum: () => 1, online: () => true, isDemo: () => !!o.demo,
    driver: () => true, chanIndex: n => (o.nochan ? -1 : n === '#p25x-gold' ? 3 : -1), sendChannel: async (i, text) => { sent.push([i, text]); return { text }; },
    kfRequest: async r => { reqs.push(r); return ++xid; }, redraw() {}, addEvent() {}, F: (...a) => F.push(a), now: () => clock };
  const g = create(k);
  return { g, sent, reqs, toasts, F, adv: ms => { clock += ms; } };
}
(async () => {
  let w = mk();
  await w.g.arm();
  t('arm asks the gateway with a rounded position', w.reqs[0] && w.reqs[0].op === 'gp' && w.reqs[0].a === 'arm' && w.reqs[0].lat === -27.5, w.reqs);
  w.g.gatewayReply({ app: 'gp', a: 'arm', ok: true, nA: 'ABCD', ttl: 600 });
  t('armed: the call is NOT sent by itself', w.sent.length === 0);
  await w.g.sendCall();
  t('the call goes on #p25x-gold as "GP nA de CALL" (a click)', JSON.stringify(w.sent) === JSON.stringify([[3, 'GP ABCD de VK4AAA']]), w.sent);
  w.g.gatewayReply({ app: 'gp', a: 'arm', ok: false, error: 'x' });
  // the QSL for our call
  t('a QSL on another channel is ignored', w.g.channelText({ from: 9, text: 'QSL ABCD WXYZ de VK4BBB', hops: 1 }, '#public') === false);
  t('our own text coming back is ignored', w.g.channelText({ from: 1, text: 'GP QQQQ de VK4AAA' }, '#p25x-gold') === false);
  t('a QSL for our call is reported to the gateway', w.g.channelText({ from: 9, text: 'QSL ABCD WXYZ de VK4BBB', hops: 2 }, '#p25x-gold') === true && w.reqs[w.reqs.length - 1].a === 'qsl' && w.reqs[w.reqs.length - 1].nB === 'WXYZ' && w.reqs[w.reqs.length - 1].hops === 2, w.reqs);
  const n = w.reqs.length;
  w.g.channelText({ from: 9, text: 'QSL ABCD WXYZ de VK4BBB', hops: 2 }, '#p25x-gold');
  t('the same QSL twice is reported once', w.reqs.length === n);
  w.g.channelText({ from: 9, text: 'QSL ZZZZ WXYZ de VK4BBB' }, '#p25x-gold');
  t('a QSL for someone else\'s code is not reported', w.reqs.length === n);
  w.g.gatewayReply({ app: 'gp', a: 'qsl', ok: true, golden: true, km: 29.6, with: 'VK4BBB', hops: 1, id: 'abc' });
  t('a confirmed golden call reaches Mesh Quest (F goldenCall)', w.F.length === 1 && w.F[0][0] === 'goldenCall' && w.F[0][1].km === 29.6, w.F);

  // B side
  w = mk();
  t('hearing a call: reported with position, hops, snr', w.g.channelText({ from: 9, text: 'GP ABCD de VK4BBB', hops: 1, snr: -4.6 }, '#p25x-gold') === true && w.reqs[0].a === 'heard' && w.reqs[0].nA === 'ABCD' && w.reqs[0].snr === -5 && w.reqs[0].lat === -27.5, w.reqs);
  t('the same call heard again is not re-reported', (w.g.channelText({ from: 9, text: 'GP ABCD de VK4BBB' }, '#p25x-gold'), w.reqs.length === 1));
  await tick(); w.g.gatewayReply({ app: 'gp', a: 'heard', ok: true, nB: 'WXYZ', ttl: 600 });
  t('the QSL is not sent by itself', w.sent.length === 0);
  await w.g.sendQsl('ABCD');
  t('QSL goes on the channel as "QSL nA nB de CALL" (a click)', JSON.stringify(w.sent) === JSON.stringify([[3, 'QSL ABCD WXYZ de VK4AAA']]), w.sent);
  w.adv(11 * 60000);
  await w.g.sendQsl('ABCD');
  t('an expired reply code cannot be sent', w.sent.length === 1);
  // refusals
  w = mk({ nopos: true }); await w.g.arm(); t('no position: not asked', w.reqs.length === 0 && w.toasts.length === 1);
  w = mk({ nochan: true }); await w.g.arm(); t('no #p25x-gold on the node: not asked', w.reqs.length === 0);
  w = mk({ demo: true }); await w.g.arm(); t('demo: not asked; and codes on the channel are ignored', w.reqs.length === 0 && w.g.channelText({ from: 9, text: 'GP ABCD de VK4BBB' }, '#p25x-gold') === false);
  w = mk(); w.g.channelText({ from: 9, text: 'GP ABCD de VK4BBB' }, '#p25x-gold'); await tick(); w.g.gatewayReply({ app: 'gp', a: 'heard', ok: false, error: 'no' });
  t('a refused report is forgotten, so a later call can try again', (w.adv(30000), w.g.channelText({ from: 9, text: 'GP ABCD de VK4BBB' }, '#p25x-gold') && w.reqs.length === 2));
  console.log(`meshgoldcall-test: ${pass} passed, ${fail} failed`);
  process.exitCode = fail ? 1 : 0;
})();
