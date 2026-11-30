const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const I = require('../js/igate.js'), M = require('../js/meshprs.js');
test('Kelly-generated APRS and MeshPRS packets use the allocated identifier without a version', () => {
  assert.equal(I.TOCALL, 'APKPGI'); assert.equal(M.TOCALL, I.TOCALL);
  assert.match(I.packet({src:'VK4AZ-9',igate:'VK4AZ-10',lat:-27.5,lon:153}), /^VK4AZ-9>APKPGI,qAO,VK4AZ-10:/);
  assert.match(I.statusPacket('VK4AZ-10','Test'), /^VK4AZ-10>APKPGI,TCPIP\*:/);
});
test('a suspended browser discards an old position even when a rate token is available', () => {
  let now = 100000; const key = 'a'.repeat(64);
  const gate = I.Gate({now:()=>now,rand:()=>0,lookup:()=>({c:'VK4AZ',s:9,y:'/>'})});
  assert.equal(gate.offer({key,lat:-27.5,lon:153,at:now}).verdict, 'queued');
  now += 60000;
  assert.equal(gate.due().length,0); assert.equal(gate.pending(),0);
});
test('fresh positions carry their observation time to the bridge', () => {
  const now = 100000, key = 'a'.repeat(64);
  const gate = I.Gate({now:()=>now,rand:()=>0,lookup:()=>({c:'VK4AZ',s:9,y:'/>'})});
  gate.offer({key,lat:-27.5,lon:153,at:now});
  assert.equal(gate.due()[0].p.at,now);
});
test('telemetry is discarded after a bridge error instead of retried after recovery', async () => {
  const source = fs.readFileSync(path.join(__dirname,'../js/igateui.js'),'utf8');
  const start = source.indexOf('    async function sendTlm() {');
  const end = source.indexOf('    // a device\'s readings',start);
  const ctx = {S:{tq:[{src:'VK4AZ-9',key:'key',body:'PARM.test',def:true,at:123}],tqAt:0},
    list:{tlm:{key:{sig:'old'}}},nodeName:()=> 'VK4AZ',Date,log:()=>{},
    bridgeCall:async()=>{throw new Error('offline');},statsDirty:false,saveList:()=>{}};
  vm.createContext(ctx); vm.runInContext(source.slice(start,end),ctx);
  await ctx.sendTlm();
  assert.equal(ctx.S.tq.length,0); assert.equal(ctx.list.tlm.key,undefined);
});
