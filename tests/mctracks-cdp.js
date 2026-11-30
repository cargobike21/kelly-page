/* Kelly Page -- GPS page > "MeshCore tracks · iGate log" (app.js mct*), driven in the REAL page over the Chrome
 * DevTools Protocol, served by a stand-in bridge on 127.0.0.1 whose /api/igate/rx answers a fixed log:
 *   two stations with positions (one a track history with a retry duplicate), one record without a position
 *   -> two rows, the right point counts, one dashed polyline each on the map, a station hidden by its checkbox,
 *   "On map" off clears the layer, the hours choice reaches the bridge, ⬇ Download KML asks format=kml
 *   node tests/mctracks-cdp.js [path to chrome/msedge]     (Node 22+, for its built-in WebSocket)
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

const now = Date.now() / 1000;
const RECS = [
  { t: now - 3600, src: 'VK4XXX-9', k: 'pos', lat: -27.60, lon: 152.76, r: 'sent', spd: 40, crs: 90, hops: 0 },
  { t: now - 3000, src: 'VK4XXX-9', k: 'pos', lat: -27.61, lon: 152.78, r: 'held' },
  { t: now - 2400, src: 'VK4XXX-9', k: 'hist', lat: -27.62, lon: 152.80, r: 'sent', seq: 4, path: ['bc40', 'fbae'], via: ['Hill Rpt', null] },
  { t: now - 2400, src: 'VK4XXX-9', k: 'hist', lat: -27.62, lon: 152.80, r: 'duplicate', seq: 5 },   // retry: counted once
  { t: now - 600, src: 'VK4YYY-7', k: 'pos', lat: -27.50, lon: 153.00, r: 'offline', why: 'APRS-IS down' },
  { t: now - 300, src: 'VK4YYY-7', k: 'pos', lat: -27.51, lon: 153.02, r: 'sent' },
  { t: now - 100, src: 'VK4YYY-7', k: 'tlm', r: 'sent' },
];
const B = { asks: [] };
const MIME = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.wav': 'audio/wav' };
const srv = http.createServer((req, res) => {
  const u = new URL(req.url, `http://127.0.0.1:${WEB}`);
  if (u.pathname === '/api/igate/rx') {
    B.asks.push(u.search);
    if (u.searchParams.get('format') === 'kml') { res.writeHead(200, { 'Content-Type': 'application/vnd.google-earth.kml+xml', 'Access-Control-Allow-Origin': '*' }); return res.end('<kml/>'); }
    res.writeHead(200, { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' });
    return res.end(JSON.stringify({ hours: +u.searchParams.get('hours'), src: null, count: RECS.length, recs: RECS }));
  }
  if (/^\/(api|ws|mesh|ble)/.test(u.pathname)) { res.writeHead(404); return res.end(); }
  const f = path.join(KP, decodeURIComponent(u.pathname === '/' ? '/index.html' : u.pathname));
  if (!f.startsWith(KP) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(res);
});

(async () => {
  await new Promise(r => srv.listen(WEB, '127.0.0.1', r));
  const br = spawn(BROWSER, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, '--no-first-run', '--window-size=1200,900', 'about:blank'], { stdio: 'ignore' });
  let ws, id = 0;
  const pend = new Map(), errs = [];
  try {
    let tab;
    for (let i = 0; i < 50 && !tab; i++) { await sleep(200); try { tab = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(t => t.type === 'page'); } catch { /* not up yet */ } }
    if (!tab) throw new Error('browser did not start');
    ws = new WebSocket(tab.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.method === 'Runtime.exceptionThrown') errs.push(m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description || m.params.exceptionDetails.text);
      if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    };
    const send = (method, params = {}) => new Promise(res => { const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
    await send('Runtime.enable'); await send('Page.enable');
    const js = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.text + ' ' + (r.result.exceptionDetails.exception && r.result.exceptionDetails.exception.description || '')); return r.result.result.value; };
    const until = async (expr, ms = 15000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (await js(expr)) return true; await sleep(250); } return false; };
    await send('Page.navigate', { url: `http://127.0.0.1:${WEB}/index.html?nosplash&nosw` });
    await sleep(500); await until(`document.readyState === 'complete'`);
    await js(`(() => { const s = JSON.parse(localStorage.getItem('kelly.settings') || '{}'); s.persona = 'shack'; s.myCall = 'VK4XXX'; localStorage.setItem('kelly.settings', JSON.stringify(s)); location.reload(); })()`);
    await sleep(800); await until(`document.readyState === 'complete' && !!window.kelly && !!window.kelly.igate()`); await sleep(800);
    await js(`document.querySelector('#persona-picker') && (document.querySelector('#persona-picker').hidden = true)`);

    await js(`document.querySelector('#nav button[data-page="gps"]').click()`);
    eq('section on the GPS page', await until(`!!document.querySelector('#mct-load') && document.querySelector('#page-gps').offsetParent !== null`), true);
    eq('map up', await until(`!!kelly.maps().bigMap`), true);
    await js(`(() => { const e = document.querySelector('#mct-hours'); e.value = '6'; e.dispatchEvent(new Event('change')); })()`);
    await js(`document.querySelector('#mct-load').click()`);
    eq('two station rows', await until(`document.querySelectorAll('#mct-list input[data-mct]').length === 2`), true);
    eq('the hours reached the bridge', B.asks[B.asks.length - 1], '?hours=6');
    eq('rows: newest first, points counted once, sent count', await js(`[...document.querySelectorAll('#mct-list li')].map(li => li.querySelector('b').textContent + ' ' + li.querySelector('small').textContent.split(' · ')[0] + ' ' + /\\d+ sent/.exec(li.textContent)[0])`),
      ['🔷 VK4YYY-7 2 1 sent', '🔷 VK4XXX-9 3 2 sent']);
    const lines = `(() => { let n = 0; kelly.maps().bigMap.eachLayer(l => { if (l instanceof L.Polyline && !(l instanceof L.Polygon) && l.options.dashArray) n++; }); return n; })()`;
    eq('two dashed tracks on the map', await js(lines), 2);
    await js(`(() => { const e = document.querySelector('#mct-list input[data-mct="VK4XXX-9"]'); e.checked = false; e.dispatchEvent(new Event('change', { bubbles: true })); })()`);
    eq('one hidden -> one track', await js(lines), 1);
    await js(`(() => { const e = document.querySelector('#mct-show'); e.checked = false; e.dispatchEvent(new Event('change')); })()`);
    eq('"On map" off -> none', await js(lines), 0);
    await js(`(() => { const e = document.querySelector('#mct-show'); e.checked = true; e.dispatchEvent(new Event('change')); })()`);
    await js(`document.querySelector('#mct-kml').click()`);
    eq('⬇ Download KML asks the bridge for KML, same hours', await until(`true`) && (await (async () => { for (let i = 0; i < 20 && !B.asks.some(a => /format=kml/.test(a)); i++) await sleep(200); return B.asks.find(a => /format=kml/.test(a)); })()), '?hours=6&format=kml');
    eq('no page errors', errs, []);
  } catch (e) {
    console.log('FAIL', e.message); fails.push(e.message);
  } finally {
    try { ws && ws.close(); } catch { /* gone */ }
    killTree(br, profile); srv.close();
    await sleep(500);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch { /* locked */ }
  }
  console.log(fails.length ? `RESULT: FAIL (${fails.length})` : 'RESULT: ALL PASS');
  process.exit(fails.length ? 1 : 0);
})();
