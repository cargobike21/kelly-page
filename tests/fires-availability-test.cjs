const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function ui(saved){
 const elements=new Map(),store=new Map(saved?[['fires',saved]]:[]);
 const $=sel=>{
  if(sel==='[data-tabs="fires"] button.on')return {dataset:{tab:'map'}};
  if(!elements.has(sel))elements.set(sel,{textContent:'',innerHTML:'',dataset:{},classList:{remove(){},add(){}},setAttribute(){}});
  return elements.get(sel);
 };
 const ctx=vm.createContext({window:{},document:{hidden:false,body:{classList:{contains:()=>false}}},navigator:{userActivation:{hasBeenActive:false}},Date,setTimeout:()=>0,clearTimeout(){},console});
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../js/fires.js'),'utf8'),ctx);
 const api=ctx.window.KellyFiresUI({$,esc:s=>String(s),store:{get:(k,v)=>store.has(k)?store.get(k):v,set:(k,v)=>store.set(k,v)},toast(){},dirty(){},settings:{firesEvery:0,firesSfx:false},saveSoon(){},fmtAgo:()=> '5m ago',currentPage:()=> 'fires',demo:()=>false,radioConnected:()=>false,addEvent(){}});
 return {api,store,$};
}
const body={app:'fires',at:Date.now(),q:14,f:[]};
const road=[1,'C','Crash',2,'Lanes affected','Test Road','Brisbane',-27.5,153,'11-30T10:00'];
test('missing traffic is unknown, with no zero-road all-clear',()=>{
 const h=ui();h.api.gatewayReply({...body,xerr:'QLDTraffic is rate limited'},null);h.api.render();
 assert.equal(h.$('#fw-err').hidden,false);assert.match(h.$('#fw-when').textContent,/UNAVAILABLE/);
 assert.equal((h.$('#fw-cards').innerHTML.match(/<b>--<\/b>/g)||[]).length,4); // three unknown road counts + response time
 assert.match(h.$('#fw-list').innerHTML,/not a confirmed all-clear/);assert.doesNotMatch(h.$('#fw-list').innerHTML,/all quiet/);
});
test('a genuinely successful empty feed can report no incidents',()=>{
 const h=ui();h.api.gatewayReply({...body,x:{at:Date.now(),q:0,f:[]}},null);h.api.render();
 assert.equal(h.$('#fw-err').hidden,true);assert.match(h.$('#fw-list').innerHTML,/No incidents reported/);
 assert.doesNotMatch(h.$('#fw-when').textContent,/UNAVAILABLE|LAST KNOWN/);
});
test('a later outage preserves recent traffic and labels its rows and counts last-known',()=>{
 const h=ui();const at=Date.now()-300000;
 h.api.gatewayReply({...body,x:{at,q:1,f:[road]}},null);h.api.gatewayReply({...body,xerr:'QLDTraffic is rate limited'},null);h.api.render();
 assert.equal(h.store.get('fires').x.at,at);assert.match(h.$('#fw-when').textContent,/LAST KNOWN/);
 assert.match(h.$('#fw-list').innerHTML,/Test Road/);assert.match(h.$('#fw-list').innerHTML,/LAST KNOWN/);assert.match(h.$('#fw-cards').innerHTML,/<b>1\*<\/b>/);
});
test('old stored error warnings survive reload, and expired traffic is not displayed',()=>{
 const h=ui({...body,got:Date.now(),xerr:'Traffic unavailable',x:{at:Date.now()-7200000,q:1,f:[road],stale:1}});h.api.render();
 assert.equal(h.$('#fw-err').hidden,false);assert.match(h.$('#fw-when').textContent,/UNAVAILABLE/);assert.doesNotMatch(h.$('#fw-list').innerHTML,/Test Road/);
 assert.match(h.$('#fw-list').innerHTML,/not a confirmed all-clear/);
});
