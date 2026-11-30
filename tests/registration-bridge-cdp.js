// Registration on a bridge (js/registration.js + bridge/kelly_ident.py), two separate browsers on one real bridge:
//   A registers online and goes away while it waits (the request is kept on the bridge, not only in A's browser);
//   B -- a fresh browser, like the Pi's headless keeper -- picks the wait up from the bridge and collects the token once
//   it's approved; A comes back and is registered from the bridge's token; B removes it and A follows (syncBridge,
//   the 5-minute bridge re-read) without a reload; A's stale "waiting" goes too.
// The registration service (kellypage.app) is MOCKED in the page -- nothing goes online. Tokens are signed by the TEST
// key (bridge/ent_token_vectors.json), pinned in both the page and the bridge for this run only.
//   node tests/registration-bridge-cdp.js [path to chrome/msedge] [python]     (Node 22+, for its built-in WebSocket)
const { spawn } = require('child_process'), fs = require('fs'), os = require('os'), path = require('path');
const killTree = require('./killtree.js');
const T = require('../js/enttoken.js');
const V = require('../bridge/ent_token_vectors.json');
const KP = path.join(__dirname, '..');
const BROWSER = process.argv[2] || ['C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', '/usr/bin/chromium', '/usr/bin/chromium-browser'].find(p => fs.existsSync(p));
// python as tests/run-all.js picks it: KELLY_PY, else the uv base python (the repo .venv's python.exe can be blocked by
// Windows Application Control), with the .venv site-packages (python3-cryptography) on PYTHONPATH
const PY = process.argv[3] || [process.env.KELLY_PY, path.join(os.homedir(), 'AppData/Roaming/uv/python/cpython-3.14-windows-x86_64-none/python.exe'),
  path.resolve(KP, '..', '.venv', 'Scripts', 'python.exe'), '/usr/bin/python3'].find(p => p && fs.existsSync(p));
const PYPATH = process.env.KELLY_PYTHONPATH || [path.resolve(KP, '..', '.venv', 'Lib', 'site-packages')].find(p => fs.existsSync(p)) || '';
const BPORT = 9600 + Math.floor(Math.random() * 150);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const signer = T.nodeEd(require('crypto')).signer(Uint8Array.from({ length: 32 }, (_, i) => i));
const token = dev => { const now = Math.floor(Date.now() / 1000);
  return T.issue({ v: 1, kid: 'kp-test', jti: 'brg1', sub: 'VK4XYZ', dev, llid: [3050002], feat: ['p25.gateway', 'p25.text.gw'],
    net: { gw: [5059999] }, iat: now, nbf: now - 60, exp: now + 30 * 86400 }, signer); };
let pass = 0; const fails = [];
const eq = (name, got, want) => { const ok = JSON.stringify(got) === JSON.stringify(want); if (ok) pass++; else fails.push(name); console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : `  got ${JSON.stringify(got)} want ${JSON.stringify(want)}`}`); };
const bridgeGet = async () => (await fetch(`http://127.0.0.1:${BPORT}/api/ident`)).json();

// a browser with its own profile (so its localStorage is its own), the test key pinned and kellypage.app mocked:
// pickup answers `approved` with `tok` when given one, else `pending`
async function browser(tok, reuse) {
  const port = 9800 + Math.floor(Math.random() * 150), profile = reuse || fs.mkdtempSync(path.join(os.tmpdir(), 'kelly-cdp-'));
  const proc = spawn(BROWSER, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--window-size=1300,900', 'about:blank'], { stdio: 'ignore' });
  let tab; for (let i = 0; i < 50 && !tab; i++) { await sleep(200); try { tab = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page'); } catch {} }
  const ws = new WebSocket(tab.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = new Map(), errors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception ? m.params.exceptionDetails.exception.description : m.params.exceptionDetails.text);
    if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  const cmd = (method, params = {}) => new Promise(res => { const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
  const js = async expr => { const m = await cmd('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); return m.result && m.result.result && m.result.result.value; };
  const until = async (expr, ms) => { for (const t0 = Date.now(); Date.now() - t0 < ms; await sleep(250)) if (await js(expr)) return true; return false; };
  await cmd('Runtime.enable'); await cmd('Page.enable');
  await cmd('Page.addScriptToEvaluateOnNewDocument', { source: `Object.defineProperty(window, 'KellyToken', { configurable: true,
      set(v) { v.KEYS['kp-test'] = '${V.keys['kp-test']}'; this.__kt = v; }, get() { return this.__kt; } });
    window.__regCalls = [];
    (() => { const real = window.fetch.bind(window), TOK = ${JSON.stringify(tok || '')};
      const ans = (o, s = 200) => Promise.resolve(new Response(JSON.stringify(o), { status: s, headers: { 'Content-Type': 'application/json' } }));
      window.fetch = (u, o) => { const url = String(u && u.url || u);
        if (!url.startsWith('https://kellypage.app')) return real(u, o);
        const p = new URL(url).pathname; window.__regCalls.push(p);
        if (p === '/api/reg/challenge') return ans({ nonce: 'test-nonce' });
        if (p === '/api/reg/register') return ans({ status: 'pending' });
        if (p === '/api/reg/pickup') return ans(TOK ? { status: 'approved', token: TOK } : { status: 'pending' });
        return ans({ error: 'not mocked' }, 404); };
    })();` });
  const open = async () => { errors.length = 0; await cmd('Page.navigate', { url: `http://127.0.0.1:${BPORT}/?ent=public&nofx&nosplash` });
    await until(`!!(window.KellyReg && KellyReg.status().checked)`, 15000); await sleep(1500); };
  return { js, until, open, errors, profile, close: () => { try { ws.close(); } catch {} killTree(proc, profile); } };
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kelly-regb-')), identDir = path.join(dir, 'ident');
  // the bridge, with the TEST key pinned (python -c: kelly_ent.KEYS before kelly_bridge.main runs)
  const bridge = spawn(PY, ['-c', `import sys, asyncio; sys.path.insert(0, ${JSON.stringify(path.join(KP, 'bridge'))})
import kelly_ent; kelly_ent.KEYS['kp-test'] = ${JSON.stringify(V.keys['kp-test'])}
sys.argv = ['kelly_bridge.py', '--port', '${BPORT}', '--ident-dir', ${JSON.stringify(identDir)}, '--kelly-state', ${JSON.stringify(path.join(dir, 's.json'))}]
import kelly_bridge; asyncio.run(kelly_bridge.main())`], { stdio: 'ignore',
    env: Object.assign({}, process.env, PYPATH ? { PYTHONPATH: [PYPATH, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter) } : {}) });
  let A, B;
  try {
    let pub = '';
    for (let i = 0; i < 50 && !pub; i++) { await sleep(200); try { pub = (await bridgeGet()).pub || ''; } catch { /* starting */ } }
    eq('bridge started with an identity', pub.length, 43);
    const tok = token(pub);

    A = await browser('');
    await A.open();
    eq('A: on the bridge key, not registered', await A.js(`(async () => [(await KellyIdent.get()).kind, KellyReg.status().registered])()`), ['bridge', false]);
    eq('A: register -> pending', await A.js(`KellyReg.register('VK4XYZ', [3050002], 'test')`), 'pending');
    eq('... the wait is kept on the bridge', await (async () => { await sleep(500); const b = await bridgeGet(); return b.pending && b.pending.call; })(), 'VK4XYZ');
    eq('... survives in pending.json', fs.existsSync(path.join(identDir, 'pending.json')), true);
    const profA = A.profile; A.close(); A = null; await sleep(1000);

    B = await browser(tok);                       // a fresh browser = the headless keeper: never registered, own storage
    await B.open();
    eq('B (never registered here): collects the token from the bridge wait', await B.until(`KellyReg.status().registered`, 10000), true);
    eq('... asked the service for it', await B.js(`__regCalls.includes('/api/reg/pickup')`), true);
    eq('... member features on in B', await B.js(`KellyEnt.allowed('p25.gateway')`), true);
    const b1 = await bridgeGet();
    eq('... the bridge keeps the token, nothing waiting', [b1.token === tok, b1.pending], [true, null]);

    A = await browser('', profA);                 // A comes back: its own browser still says "waiting"
    await A.open();
    eq('A again: registered from the bridge token', await A.js(`[KellyReg.status().registered, KellyReg.status().call]`), [true, 'VK4XYZ']);
    eq("... A's stale wait cleared, no pickup needed", await A.js(`[KellyReg.status().pending, localStorage.getItem('kelly.reg.pending'), __regCalls.includes('/api/reg/pickup')]`), [null, null, false]);

    await B.js(`KellyReg.remove()`);
    eq('B removes it: gone from the bridge', (await bridgeGet()).token, '');
    eq('A still registered until it re-reads the bridge', await A.js(`KellyReg.status().registered`), true);
    await A.js(`KellyReg.syncBridge()`);
    eq('A follows after the bridge re-read (no reload)', await A.js(`[KellyReg.status().registered, KellyEnt.allowed('p25.gateway')]`), [false, false]);

    await B.js(`KellyReg.register('VK4XYZ', [3050002], 'again')`);
    await sleep(500);
    eq('a new wait from B', ((await bridgeGet()).pending || {}).call, 'VK4XYZ');
    eq('no page errors', [A.errors.slice(), B.errors.slice()], [[], []]);
  } catch (e) { fails.push('exception'); console.log('FAIL exception ' + (e.stack || e)); }
  finally {
    if (A) A.close(); if (B) B.close();
    try { bridge.kill(); } catch {}
    console.log(fails.length ? `RESULT: FAIL (${fails.length}): ${fails.join(', ')}` : `RESULT: ALL PASS (${pass})`);
    setTimeout(() => { try { fs.rmSync(dir, { recursive: true, force: true }); } catch {} process.exit(fails.length ? 1 : 0); }, 500);
  }
})();
