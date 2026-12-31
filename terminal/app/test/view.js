// Drives the real view-only app: demo screens, then first run → Kite login (pretend) → live data → login expired.
const { _electron } = require('playwright'), assert = require('assert'), http = require('http'), fs = require('fs'), os = require('os'), path = require('path'), { fake } = require('./feed');
const exe = process.env.MPT_EXE, shots = path.join(__dirname, '..', 'shots-view'); fs.mkdirSync(shots, { recursive: true });
const until = async (f, what, n = 600) => { for (let i = 0; i < n; i++) { if (await f()) return; await new Promise((r) => setTimeout(r, 100)); } throw new Error('timed out: ' + what); };
(async () => {
  const errs = [], dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mpv-')), F = fake(Date.now), base = await F.start();
  const page = http.createServer((q, r) => { r.writeHead(200, { 'Content-Type': 'text/html' }); r.end(q.url === '/login' ? '<script>location.href="/done?status=success&request_token=once"</script>' : 'should never load'); if (q.url !== '/login' && !/favicon/.test(q.url)) errs.push('the code left the app: ' + q.url); }); await new Promise((r) => page.listen(0, '127.0.0.1', r));
  const open = async (demo) => { const app = await _electron.launch({ ...(exe ? { executablePath: exe } : {}), args: [...(exe ? [] : [path.join(__dirname, '..'), '--view']), ...(demo ? ['--demo'] : [])], env: { ...process.env, MPT_TEST_DIR: dir, MPT_TEST_KITE: base, MPT_TEST_LOGIN: `http://127.0.0.1:${page.address().port}/login` } }), w = await app.firstWindow(); w.on('pageerror', (e) => errs.push(String(e.stack || e).slice(0, 700))); return [app, w]; };
  const tour = async (w, tag) => { for (const [n, id] of [['Live desk', 'desk'], ['OI + Chart', 'sig'], ['Alerts', 'al'], ['OI live', 'oi'], ['Settings', 'set']]) { await w.click(`nav button:has-text("${n}")`); await w.waitForTimeout(900); assert.equal(await w.locator('.page.on').getAttribute('id'), 'p-' + id);
    assert.ok(await w.evaluate(() => document.documentElement.scrollWidth <= innerWidth), n + ' is wider than the window'); if (tag) await w.screenshot({ path: path.join(shots, tag + id + '.png') }); } };
  let [app, w] = await open(true); await w.waitForSelector('.conn.demo'); await w.waitForTimeout(2000); await tour(w, 'view-');
  assert.deepEqual(await w.locator('nav button').allTextContents(), ['Live desk', 'OI + Chart', 'Alerts', 'OI live', 'Settings']); assert.ok(!/\b(buy|sell|bought|bot)\b/i.test(await w.textContent('#p-al')), 'alerts tell people to trade'); assert.ok(!await w.locator('#stop').isVisible()); assert.ok(!await w.locator('#attn').isVisible()); assert.equal(await w.locator('#pats1 button').count(), 2); await app.close();

  [app, w] = await open(false); await w.waitForSelector('#p-set.on #key'); assert.match(await w.textContent('#conn'), /Not connected/);
  await w.click('#login'); await w.waitForSelector('dialog:has-text("Not complete")'); await w.click('dialog button');
  await w.fill('#key', 'mykey'); await w.fill('#secret', 's3cret'); await w.click('#login'); await w.waitForSelector('.conn.ok', { timeout: 30000 }); await w.waitForSelector('#p-desk.on');
  await until(async () => /25,010/.test(await w.textContent('#quotes')), 'price'); await until(async () => /Bullish|Bearish|Not clear/.test(await w.textContent('#oidir')), 'OI', 900);
  const saved = fs.readFileSync(path.join(dir, 'kite.json'), 'utf8'); for (const x of ['mykey', 's3cret', 'day-token']) assert.ok(!saved.includes(x), 'stored in plain text: ' + x);
  assert.deepEqual(await w.evaluate(async () => { const c = await desk.getCfg(); return [c.hasSecret, 'secret' in c, 'token' in c]; }), [true, false, false]);
  await tour(w, ''); assert.ok(!(F.seen.some((x) => /order|position|margin|gtt/.test(x))), 'asked for something private'); await app.close();

  [app, w] = await open(false); await w.waitForSelector('.conn.ok', { timeout: 30000 });                    // same day: no second login
  F.st.reject = true; await until(async () => /Log in to Kite/.test(await w.textContent('#conn')), 'expired login'); await w.waitForSelector('#p-set.on'); await app.close();
  F.srv.close(); page.close(); assert.deepEqual(errs, []); console.log('all view app checks passed'); process.exit(0);
})().catch((e) => { fs.writeSync(1, '\n::error::' + String(e.stack || e).replace(/%/g, '%25').replace(/\r?\n/g, '%0A').slice(0, 1800) + '\n'); process.exit(1); });
