// Drives the real app: demo screens, then a pretend droplet (wrong key, live data, alert, stop, lost link).
const { _electron } = require('playwright'), { WebSocketServer } = require('ws'), assert = require('assert');
const fs = require('fs'), os = require('os'), path = require('path');
const exe = process.env.MPT_EXE, shots = path.join(__dirname, '..', 'shots'); fs.mkdirSync(shots, { recursive: true });
const open = (dir, demo) => _electron.launch({ ...(exe ? { executablePath: exe } : {}), args: [...(exe ? [] : [path.join(__dirname, '..')]), ...(demo ? ['--demo'] : [])], env: { ...process.env, MPT_TEST_DIR: dir } });
const until = async (f, what) => { for (let i = 0; i < 80; i++) { if (await f()) return; await new Promise((r) => setTimeout(r, 100)); } throw new Error('timed out: ' + what); };
(async () => {
  process.on('exit', () => { if (errs.length) fs.writeSync(1, '\n::error::page errors ' + errs.join(' | ').replace(/\r?\n/g, '%0A').slice(0, 1500) + '\n'); });
  const errs = [], dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mpt-'));
  let app = await open(dir, true), w = await app.firstWindow(); w.on('pageerror', (e) => errs.push(String(e.stack || e).slice(0, 700)));
  await w.waitForSelector('.conn.demo'); await w.waitForTimeout(2500);
  for (const [n, id] of [['Live desk', 'desk'], ['OI + Chart', 'sig'], ['Alerts', 'al'], ['Positions', 'pos'], ['OI live', 'oi'], ['Bots', 'bots'], ['Settings', 'set']]) {
    await w.click(`nav button:has-text("${n}")`); await w.waitForTimeout(900);
    assert.equal(await w.locator('.page.on').getAttribute('id'), 'p-' + id);
    assert.ok(await w.evaluate(() => document.documentElement.scrollWidth <= innerWidth), n + ' is wider than the window');
    assert.deepEqual(await w.evaluate(() => [...document.querySelectorAll('.page.on .bar, .page.on .panel')].filter((x) => x.scrollWidth > x.clientWidth + 1).map((x) => x.id || x.className)), [], n + ' has something cut off');
    await w.screenshot({ path: path.join(shots, id + '.png') });
  }
  await w.click('nav button:has-text("Live desk")'); assert.match(await w.textContent('#mood'), /Quiet.*about 49 points.*10%/s); assert.equal(await w.textContent('#mood .scale .on'), 'Quiet');
  await w.click('nav button:has-text("OI + Chart")'); await w.click('.card[data-sym=NIFTY]'); await w.waitForTimeout(700); assert.match(await w.textContent('#sighead'), /NIFTY, 3 min/); assert.ok(await w.locator('#sigfeed .pick').count() > 3); await w.locator('#sigfeed .pick').nth(2).click(); await w.waitForTimeout(400); assert.match(await w.textContent('#info2'), /Latest/); await w.click('#pats2 button:has-text("Bot")'); await w.waitForTimeout(300); await w.click('#pats2 button:has-text("Off")'); await w.waitForTimeout(300); await w.click('#pats2 button:has-text("All")'); await w.waitForTimeout(400); assert.equal(await w.locator('.step').count(), 6);
  await w.screenshot({ path: path.join(shots, 'sig2.png') });
  await w.click('#stop'); await w.screenshot({ path: path.join(shots, 'stop.png') });
  await w.click('dialog .danger'); await w.waitForSelector('dialog:has-text("no new buys")'); await w.click('dialog button');
  assert.match(await w.textContent('#stop'), /No bot is buying/); await app.close();

  const got = [], srv = new WebSocketServer({ port: 0, host: '127.0.0.1' }); let sock; const say = (t, d) => sock.send(JSON.stringify({ t, d }));
  srv.on('connection', (c) => c.on('message', (b) => {
    const m = JSON.parse(b); sock = c; got.push(m);
    if ('key' in m) { if (m.key !== 'right') { say('denied', {}); return c.close(); }
      say('hello', { version: 't', alerts: [] }); say('bots', [{ id: 'oi', name: 'OI bot', what: '', state: 'ok', orders: 'on', age: 0 }]);
      say('tick', { px: { NIFTY: { ltp: 25001, prev: 24900 } }, feed: true, open: true, now: '10:00:05', min: '2026-01-15T10:00' }); }
    if (m.op === 'candles') { say('candles', { sym: m.sym, rows: Array.from({ length: 60 }, (_, i) => [1768468500 + i * 60, 10, 12, 9, 11]) });
      say('marks', { [m.sym]: { 3: [{ t: 1768471200, names: ['Double top'], side: 'bear', bot: false, note: 'neckline broken', lines: [[1768468680, 12, 1768470300, 12], [1768469400, 9, 1768471200, 9]] }], 5: [], 15: [] } }); }
    if (m.op === 'stop_all') say('did', ['OI bot: no new buys']);
  }));
  await new Promise((r) => srv.on('listening', r)); const host = '127.0.0.1:' + srv.address().port;
  app = await open(dir, false); w = await app.firstWindow(); w.on('pageerror', (e) => errs.push(String(e.stack || e).slice(0, 700)));
  await w.fill('#host', host); await w.fill('#key', 'wrong'); await w.click('form button:not([type=button])');
  await until(async () => /Wrong key/.test(await w.textContent('#conn')), 'wrong key is shown');
  await w.click('nav button:has-text("Settings")'); await w.fill('#key', 'right'); await w.click('form button:not([type=button])');
  await w.waitForSelector('.conn.ok'); await until(async () => /25,001/.test(await w.textContent('#quotes')), 'price'); assert.match(await w.textContent('#mood'), /No reading now/);
  say('mood', { day: '2026-01-15', at: '09:45', grade: 4, pts: 120, big: 75, chance: 51 }); await w.waitForSelector('#mood .moodtop b:has-text("Wild")');
  say('mood', { day: '2026-01-15', at: '09:30', grade: 4, pts: 120, big: 75, chance: 51 }); await w.waitForSelector('#mood:has-text("No reading now")');   // too old
  const saved = fs.readFileSync(path.join(dir, 'connection.json'), 'utf8'); assert.ok(!saved.includes('right'), 'key is stored in plain text');
  say('alert', { id: '1', ts: Math.floor(Date.now() / 1000), time: '10:00', sev: 3, title: 'No stop <img src=x>', text: 'test' }); await w.waitForSelector('#alerts b:has-text("No stop <img src=x>")');
  await w.waitForSelector('nav .new:has-text("1 new")'); say('alert', { id: '2', ts: Math.floor(Date.now() / 1000) + 5, day: '2026-01-15', time: '10:01', sev: 2, bot: 'OI bot', label: 'BUY', group: 'buy', side: 'CE', title: 'NIFTY BUY CE', text: 'x' }); await w.waitForSelector('nav .new:has-text("2 new")');
  await w.click('nav button:has-text("OI + Chart")'); await w.waitForSelector('#sigfeed b:has-text("Double top")'); await w.waitForTimeout(500);
  await w.click('nav button:has-text("Alerts")'); assert.equal(await w.locator('nav .new').count(), 0); assert.equal(await w.locator('.al.new').count(), 2); assert.equal(await w.locator('.al .tag').first().textContent(), 'BUY CE');
  assert.ok(!got.some((m) => m.op === 'stop_all')); await w.click('#stop'); await w.click('dialog .danger'); await w.waitForSelector('dialog:has-text("OI bot: no new buys")');
  assert.equal(got.filter((m) => m.op === 'stop_all').length, 1); await w.click('dialog button');
  sock.close(); await until(async () => /old/.test(await w.textContent('#banner')), 'old numbers warning'); await w.waitForSelector('.conn.ok');
  await app.close(); srv.close(); assert.deepEqual(errs, []); console.log('all app checks passed');
})().catch((e) => { fs.writeSync(1, '\n::error::' + String(e.stack || e).replace(/%/g, '%25').replace(/\r?\n/g, '%0A').slice(0, 1800) + '\n'); process.exit(1); });
