/* Kelly Page -- the Baofeng DM-32UV profile (P25X DM-32UV data interface spec, section 11 / Appendix B), in the real
 * page over CDP, with the demo radio pretending to be a DM-32UV (index.html?demo=dm32uv):
 *   1. detection: MODEL 529 + version record 00 -> "Baofeng DM-32UV", experimental, Command mode
 *   2. caps: no PA / power / CCR controls; Tait-only polls (PA temp, fwd/rev power) never sent; CCR home refused kindly
 *   3. flows: a CCDI text -> PROGRESS 37 -> receipt 1D1 = delivered; status update -> ACK RING; RSSI polled;
 *      received text / call alert / position beacon (injected Appendix B frames) show up; ERROR 001 is learnt
 *   4. ?demo (no value) is still the Tait TP9400
 *   node tests/dm32uv-cdp.js [path to chrome/msedge]     (Node 22+)
 * Throwaway browser profile; prints PASS/FAIL lines and RESULT: ALL PASS / FAIL. */
'use strict';
const { spawn } = require('child_process');
const killTree = require('./killtree');
const fs = require('fs'), os = require('os'), path = require('path'), http = require('http');
const BROWSER = process.argv[2] && process.argv[2] !== '-' ? process.argv[2] : ['C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Google/Chrome/Application/chrome.exe', '/usr/bin/chromium'].find(p => fs.existsSync(p));
const KP = path.resolve(__dirname, '..');
const PORT = 9300 + Math.floor(Math.random() * 500), WEB = PORT + 600;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'kelly-cdp-'));
const fails = [];
const eq = (name, got, want) => { const ok = JSON.stringify(got) === JSON.stringify(want); console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : `: got ${JSON.stringify(got)} want ${JSON.stringify(want)}`}`); if (!ok) fails.push(name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const MIME = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.webmanifest': 'application/manifest+json' };
const srv = http.createServer((req, res) => {
  const u = new URL(req.url, `http://127.0.0.1:${WEB}`);
  if (/^\/(api|ws|mesh|ble)/.test(u.pathname)) { res.writeHead(404); return res.end(); }
  const f = path.join(KP, decodeURIComponent(u.pathname === '/' ? '/index.html' : u.pathname));
  if (!f.startsWith(KP) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(res);
}).listen(WEB, '127.0.0.1');

(async () => {
  const br = spawn(BROWSER, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--window-size=1300,900', 'about:blank'], { stdio: 'ignore' });
  try {
    let tab; for (let i = 0; i < 50 && !tab; i++) { await sleep(200); try { tab = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(t => t.type === 'page'); } catch {} }
    const ws = new WebSocket(tab.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
    let id = 0; const pend = new Map(), errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception ? m.params.exceptionDetails.exception.description : m.params.exceptionDetails.text);
      if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    };
    const cmd = (method, params = {}) => new Promise(res => { const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
    const js = async expr => { const m = await cmd('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); return m.result && m.result.result && m.result.result.value; };
    const open = async (q, ms) => { errors.length = 0; await cmd('Page.navigate', { url: `http://127.0.0.1:${WEB}/index.html?${q}` }); await sleep(ms); };
    const until = async (expr, ms = 8000) => { for (const t = Date.now(); Date.now() - t < ms; await sleep(250)) if (await js(expr)) return true; return false; };
    await cmd('Runtime.enable'); await cmd('Page.enable');

    // ---- 1. detection
    await open('demo=dm32uv&nofx&nosplash', 2000);
    eq('connects and identifies', await until(`window.kelly && kelly.state.conn.mode === 'command' && kelly.state.radio.versions['00'] === 'DM-32UV'`, 15000), true);
    eq('model / CCDI / serial', await js(`[kelly.state.radio.model, kelly.state.radio.ccdi, kelly.state.radio.serial].join('|')`), 'DM-32UV|03.06|DM32A1B2C3D4');
    eq('demo label', await js(`kelly.state.conn.label`), 'Demo radio (simulated Baofeng DM-32UV)');
    eq('dashboard name', await js(`document.getElementById('d-model').textContent`), 'Baofeng DM-32UV · experimental');
    eq('admin tag', await js(`document.getElementById('a-model-tag').textContent`), 'Baofeng DM-32UV · experimental');
    eq('Admin demo radio select follows ?demo=dm32uv', await js(`document.getElementById('a-demo-radio').value`), 'dm32uv');

    // ---- 2. caps
    eq('forward-power tiles hidden', await js(`[...document.querySelectorAll('[data-cap="fwdpower"]')].every(e => e.classList.contains('cap-off'))`), true);
    eq('PA / external speaker toggles hidden', await js(`[...document.querySelectorAll('[data-cap="pa"],[data-cap="extspk"]')].every(e => e.classList.contains('cap-off'))`), true);
    eq('Developer CCR tab hidden', await js(`document.querySelector('[data-tab="ccr"][data-cap="ccr"]').classList.contains('cap-off')`), true);
    eq('CCR home option disabled', await js(`document.querySelector('#a-home option[value="ccr"]').disabled`), true);
    eq('Tait-only queries marked unsupported', await js(`['q045047', 'q045318', 'q045319', 'q011', 'f0200'].map(w => kelly.state.unsupported.has(w)).join()`), 'true,true,true,true,true');
    eq('init commands all accepted (no ERROR during connect)', await js(`kelly.state.events.filter(e => e.cat === 'error').map(e => e.text)`), []);
    eq('RSSI polled (q5063)', await until(`typeof kelly.state.radio.rssi === 'number'`, 8000), true);
    eq('channel read (PROGRESS 21 / 31)', await js(`kelly.state.radio.zone + '|' + kelly.state.radio.channel + '|' + !!kelly.state.radio.chanName`), '1|12|true');
    await js(`(() => { const s = document.getElementById('a-home'); s.value = 'ccr'; s.onchange(); })()`); await sleep(600);
    eq('CCR home refused, Command kept', await js(`kelly.settings.home + '|' + kelly.state.conn.mode`), 'command|command');
    eq('a friendly toast, never "blocked"', await js(`(() => { const t = [...document.querySelectorAll('.toast')].map(e => e.textContent).join(' '); return /no CCR mode/.test(t) && !/blocked/i.test(t); })()`), true);

    // ---- 3. flows
    await js(`document.querySelector('#nav [data-page="messages"]').click()`); await sleep(300);
    await js(`(() => { document.getElementById('m-dest').value = '5059999'; document.getElementById('m-text').value = 'PING'; document.getElementById('m-send').click(); })()`);
    eq('text sent as CCDI d21 (not a Kelly frame)', await until(`kelly.state.messages.some(m => m.dir === 'out' && m.text === 'PING' && !m.via)`, 3000), true);
    eq('text delivered (PROGRESS 1D1 receipt)', await until(`kelly.state.messages.some(m => m.dir === 'out' && m.text === 'PING' && m.state === 'acked')`, 6000), true);

    await js(`document.querySelector('#nav [data-page="status"]').click()`); await sleep(300);
    await js(`(() => { document.getElementById('s-dest').value = '5059999'; document.querySelector('#s-buttons [data-status="7"]').click(); document.getElementById('s-send').click(); })()`);
    eq('status 7 sent and ACKed (RING 4700A)', await until(`kelly.state.statuses.some(s => s.dir === 'out' && s.code === 7 && s.acked)`, 6000), true);

    // Kelly data in P25 Transparent (spec 11.6 / B.7.1): an APRS position over P25 = t02zH, one Kelly frame, zzz, back to Command
    await js(`(() => { Object.assign(kelly.settings.aprs, { lat: '-27.6', lon: '152.7', via: 'p25' }); document.getElementById('ap-now').click(); })()`);
    eq('Kelly frame: radio steps into P25 Transparent', await until(`kelly.state.conn.mode === 'transparent'`, 5000), true);
    eq('Kelly frame: sent, escaped (zzz) and back in Command mode', await until(`kelly.state.conn.mode === 'command' && kelly.state.events.some(e => /Position sent over P25/.test(e.text))`, 20000), true);

    const F = `kelly.CCDI.frame`;
    await js(`kelly.inject(${F}('r', '47040FF1050002-5059999-' + kelly.CCDI.textToHex('PONG via VK4XXX')) + '.')`); await sleep(400);
    eq('received text (RING 47040FF) in Messages', await js(`kelly.state.messages.some(m => m.dir === 'in' && /PONG via VK4XXX/.test(m.text))`), true);
    await js(`kelly.inject(${F}('r', '47001FF4D10F2') + '.')`); await sleep(400);
    eq('received call alert (RING 47001FF)', await js(`kelly.state.calls.some(c => c.detail === 'Call alert' && c.from === 5050610)`), true);
    await js(`kelly.inject(${F}('l', '0050504560$GPRMC,043102,A,2727.2560,S,15303.4090,E,0.0,0.0,081226,,') + '.')`); await sleep(400);
    eq('another radio\'s beacon on the map (B.6.2)', await js(`(() => { const u = kelly.state.units[5050456]; return !!(u && u.fix && Math.abs(u.fix.lat + 27.4543) < 0.001); })()`), true);
    eq('unsupported command answered ERROR 001 and learnt', await js(`kelly.send('w0002', { quiet: true }).then(r => !r.ok && kelly.state.unsupported.has('w040002'))`), true);
    eq('no page errors (DM-32UV demo)', errors.slice(), []);

    // ---- 4. the Tait demo is unchanged
    await open('demo&nofx&nosplash', 2000);
    eq('?demo is still the TP9400', await until(`window.kelly && kelly.state.radio.model === 'TP9400' && kelly.state.conn.mode === 'command'`, 15000), true);
    eq('TP9400 dashboard name', await js(`document.getElementById('d-model').textContent`), 'Tait TP9400');
    eq('TP9400: CCR home option available', await js(`document.querySelector('#a-home option[value="ccr"]').disabled`), false);
    eq('no page errors (TP9400 demo)', errors.slice(), []);
    ws.close();
  } catch (e) { fails.push('crash: ' + e.message); console.log(e); }
  finally { killTree(br, profile); srv.close(); }
  console.log(`\n${fails.length ? fails.length + ' failed' : 'all passed'}\nRESULT: ${fails.length ? 'FAIL' : 'ALL PASS'}`);
  process.exit(fails.length ? 1 : 0);
})();
