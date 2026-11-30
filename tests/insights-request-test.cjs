const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
function setup(request) {
  const source = fs.readFileSync(path.join(__dirname, '../js/app.js'), 'utf8');
  const start = source.indexOf('  async function insAsk(auto) {');
  const end = source.indexOf('  function insEvent(e)', start);
  const ctx = {ins: {ask: null, error: '', d: null}, state: {conn: {connected: true}},
    rfBusy: () => false, dirty: () => {}, KF: {request}, Date, sent: 0};
  ctx.rfSendContainer = () => {ctx.sent++; return 42;};
  vm.createContext(ctx); vm.runInContext(source.slice(start, end), ctx);
  return ctx;
}
test('concurrent page-open syncs retain one request while encoding yields', async () => {
  let resolve;
  const ctx = setup(() => new Promise(r => {resolve = r;}));
  const first = ctx.insAsk(true), second = ctx.insAsk(true);
  assert.ok(ctx.ins.ask); assert.equal(ctx.sent, 0);
  resolve(Uint8Array.of(1)); await Promise.all([first, second]);
  assert.equal(ctx.sent, 1); assert.equal(ctx.ins.ask.xid, 42);
});
test('encoding failure releases pending sync and reports the error', async () => {
  const ctx = setup(async () => {throw new Error('encoding failed');});
  await ctx.insAsk(false);
  assert.equal(ctx.ins.ask, null); assert.equal(ctx.ins.error, 'encoding failed');
  assert.equal(ctx.sent, 0);
});
