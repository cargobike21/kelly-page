/* Experimental APX bench UI. No background RF, retries or saved credentials. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let ready = false, capabilities = 0, busy = false, nextSend = 0;
  function controls() {
    $('check').disabled = busy;
    $('bridge-token').disabled = busy;
    const cooling = Date.now() < nextSend;
    $('hello').disabled = busy || !ready || cooling;
    $('send').disabled = busy || !ready || cooling || !(capabilities & 1);
  }
  async function api(path, body) {
    if (!/^https?:$/.test(location.protocol)) throw new Error('Open this page from your Pi’s Kelly bridge, rather than as a file.');
    const headers = { 'X-Kelly-APX': '1', 'X-Kelly-Token': $('bridge-token').value };
    const options = { method: body === undefined ? 'GET' : 'POST', headers, cache: 'no-store', credentials: 'same-origin' };
    if (body !== undefined) { headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    const response = await fetch(`/api/apx/${path}`, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `APX request failed (${response.status})`);
    if (body !== undefined) { nextSend = Date.now() + 3000; setTimeout(controls, 3050); }
    return result;
  }
  async function action(fn) {
    busy = true; controls();
    try { await fn(); }
    catch (error) { $('result').textContent = error.message; capabilities = 0; }
    finally { busy = false; controls(); }
  }
  $('check').addEventListener('click', () => action(async () => {
    ready = false; capabilities = 0;
    const status = await api('status');
    ready = Boolean(status.enabled && status.transmit_enabled && status.route && status.route.ready);
    capabilities = status.negotiated_families || 0;
    $('status').textContent = JSON.stringify(status, null, 2);
    $('result').textContent = ready ? 'Ready for a manually requested HELLO. No RF test was performed by this status check.' : 'Transmission is unavailable. Check the status details and bridge configuration.';
  }));
  $('hello').addEventListener('click', () => action(async () => {
    capabilities = 0;
    $('result').textContent = 'Waiting for one correlated gateway reply…';
    const result = await api('hello', {});
    capabilities = result.ok ? result.negotiated_families || 0 : 0;
    $('result').textContent = JSON.stringify(result, null, 2);
  }));
  $('send').addEventListener('click', () => action(async () => {
    const dst = Number($('destination').value), text = $('message').value;
    if (!Number.isInteger(dst) || dst < 1 || dst > 16777215 || !text.trim()) throw new Error('Enter a valid radio ID and some test text.');
    if (new TextEncoder().encode(text).length > 237) throw new Error('Keep the text below 238 UTF-8 bytes.');
    const frame = window.CCDI.KellyFrame.text(dst, text).slice(0, -1); // remove Tait-only CR terminator
    const hex = Array.from(frame, c => (c.charCodeAt(0) & 255).toString(16).padStart(2, '0')).join('');
    $('result').textContent = 'Waiting for the gateway envelope receipt…';
    const result = await api('send', { family: 'kelly', hex });
    if (!result.ok) capabilities = 0;
    $('result').textContent = JSON.stringify(result, null, 2);
  }));
  $('bridge-token').addEventListener('input', () => { ready = false; capabilities = 0; controls(); });
  controls();
})();
