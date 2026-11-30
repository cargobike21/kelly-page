const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
function link() {
  const root = {CCDI: {}};
  vm.runInNewContext(fs.readFileSync(require('node:path').join(__dirname, '../js/transport.js'), 'utf8'), {
    window: root, AbortController, AbortSignal, Uint8Array, setTimeout,
  });
  const t = new root.KellyTransports.ApxTransport('test');
  t.connected = true; t.capabilities = 3;
  return t;
}
const expired = () => Object.assign(new Error('Expired'), {status: 410, code: 'apx_session_expired'});
test('expired unsent request renews once and preserves the original payload', async () => {
  const t = link(), calls = [];
  t.post = async (path, body) => {
    calls.push({path, body});
    if (calls.length === 1) throw expired();
    if (path === 'hello') return {ok: true, status: 'gateway_codec_negotiated', negotiated_families: 3, negotiated_version: 2};
    return {ok: true};
  };
  assert.equal((await t.send('kelly', Uint8Array.of(1, 2))).ok, true);
  assert.deepEqual(calls.map(c => c.path), ['send', 'hello', 'send']);
  assert.equal(calls[0].body.hex, calls[2].body.hex);
  assert.equal(t.version, 2); assert.equal(t.leaseExpired, false);
});
test('ambiguous send failures are never replayed', async () => {
  const t = link(); let sends = 0;
  t.post = async () => { sends++; throw Object.assign(new Error('timeout'), {status: 503}); };
  await assert.rejects(t.send('kelly', Uint8Array.of(1)), /timeout/);
  assert.equal(sends, 1);
});
test('failed renewal closes the visible connection', async () => {
  const t = link(); let calls = 0;
  t.post = async () => { if (++calls === 1) throw expired(); throw new Error('no gateway reply'); };
  await assert.rejects(t.send('kelly', Uint8Array.of(1)), /Could not renew/);
  assert.equal(t.connected, false); assert.equal(t.abort.signal.aborted, true);
});
test('cancelled request is not sent after renewal', async () => {
  const t = link(); let calls = 0, pending = true;
  t.post = async path => {
    calls++;
    if (path === 'send') throw expired();
    pending = false;
    return {ok: true, status: 'gateway_codec_negotiated', negotiated_families: 3};
  };
  const result = await t.send('kelly', Uint8Array.of(1), () => pending);
  assert.equal(result.status, 'cancelled'); assert.equal(calls, 2);
});
