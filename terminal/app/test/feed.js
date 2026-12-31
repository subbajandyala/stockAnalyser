// The data engine against a pretend Kite: a day opened at 11:00 shows the whole morning, then follows live; no address that trades exists.
'use strict';
const http = require('http'), assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path');
const { Kite } = require('../view/kite'), { Feed } = require('../view/feed');
exports.fake = (nowMs) => {
  const seen = [], st = { oi: 0, bad: 0, spot: 25010, reject: false }, IST = 19800000, D = (ms) => new Date(ms + IST).toISOString(), pad = (s) => s.slice(0, 19) + '+0530';
  const exps = [5, 12, 19].map((d) => D(nowMs() + d * 86400000).slice(0, 10)), csv = (ex) => { const [n, c, s, lot] = ex === 'NFO' ? ['NIFTY', 25000, 50, 65] : ['SENSEX', 81600, 100, 20], out = ['instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange']; let k = ex === 'NFO' ? 1000 : 5000;
    for (const e of exps) for (let i = -12; i <= 12; i++) for (const t of ['CE', 'PE']) out.push([++k, 1, `${n}${e.replace(/-/g, '')}${c + i * s}${t}`, `"${n}"`, 0, e, c + i * s, 0.05, lot, t, ex + '-OPT', ex].join(',')); return out.join('\n') + '\n'; };
  const srv = http.createServer((q, r) => {
    const u = new URL(q.url, 'http://x'), send = (d, c = 200) => { r.writeHead(c); r.end(JSON.stringify(d)); }; seen.push(q.method + ' ' + u.pathname);
    if (u.pathname === '/session/token') { let b = ''; q.on('data', (x) => b += x).on('end', () => { st.form = new URLSearchParams(b); send({ data: { access_token: 'day-token' } }); }); return; }
    if (q.headers.authorization !== 'token mykey:day-token' || st.reject) return send({ message: 'Incorrect `api_key` or `access_token`.', error_type: 'TokenException' }, 403);
    if (st.bad-- > 0) return send({ message: 'Too many requests', error_type: 'NetworkException' }, 429);
    if (u.pathname === '/quote') return send({ data: Object.fromEntries(u.searchParams.getAll('i').map((k) => { const s = /SENSEX/.test(k) ? 81650 : /BANK/.test(k) ? 62500 : /VIX/.test(k) ? 13.5 : st.spot, opt = /(CE|PE)$/.test(k); return [k, { last_price: opt ? (/CE$/.test(k) ? 100 : 100 + st.oi) : s, oi: opt ? 65000 + (/PE$/.test(k) ? 0 : st.oi * 6500) : 0, ohlc: { open: s, high: s, low: s, close: s - 50 } }]; })) });
    if (/^\/instruments\/(NFO|BFO)$/.test(u.pathname)) { r.writeHead(200); return r.end(csv(u.pathname.slice(13))); }
    const h = u.pathname.match(/historical\/(\d+)\/(\w+)/); if (!h) return send({ message: 'no' }, 404);
    const base = h[1] === '265' ? 81600 : h[1] === '260105' ? 62400 : +h[1] < 9999 ? 100 : 25000, step = { minute: 60000, '5minute': 300000, day: 86400000 }[h[2]], out = [];
    for (let d = 5; d >= 0; d--) { const o = Date.parse(D(nowMs() - d * 86400000).slice(0, 10) + 'T09:15:00Z') - IST; if ([0, 6].includes(new Date(o + IST).getUTCDay())) continue;
      for (let t = o; t < o + 375 * 60000 && t <= nowMs(); t += step) { const i = (t - o) / 60000, c = base + Math.sin(i / 9) * base / 1500; const w = h[2] === 'day' ? base / 150 : base / 4000; out.push([pad(D(t)), c, c + w, c - w, c + base / 9000, 10, ...(u.searchParams.get('oi') ? [65000 + i * 65] : [])]); } }
    send({ data: { candles: out } });
  });
  return { srv, seen, st, start: () => new Promise((r) => srv.listen(0, '127.0.0.1', () => r('http://127.0.0.1:' + srv.address().port))) };
};
if (require.main === module) (async () => {
  let now = Date.parse('2026-12-31T11:00:10+05:30'); const F = exports.fake(() => now), base = await F.start(), got = {}, all = [], k = new Kite(base, { quote: 200, historical: 30, other: 10 }), dir = fs.mkdtempSync(path.join(os.tmpdir(), 'view-'));
  const until = async (f, what) => { for (let i = 0; i < 900; i++) { if (f()) return; await new Promise((r) => setTimeout(r, 100)); } throw new Error('timed out: ' + what); };
  for (const p of ['/orders/regular', '/portfolio/positions', '/user/margins', '/gtt/triggers', '/quote/../orders']) await assert.rejects(k.get(p), /not allowed/);
  k.key = 'mykey'; k.token = await k.session('mykey', 's3cret', 'once'); assert.equal(F.st.form.get('checksum'), require('crypto').createHash('sha256').update('mykeyonces3cret').digest('hex')); assert.ok(!F.st.form.has('api_secret'));
  F.st.bad = 1; const feed = new Feed(k, dir, (t, d) => { got[t] = d; all.push(t); }, () => now); feed.start();
  await until(() => got.oi && got.oi.rows.NIFTY && got.oi.rows.SENSEX && got.marks, 'OI and patterns'); const n = got.oi.rows.NIFTY;
  assert.equal(got.conn.c, 'ok'); assert.equal(got.oi.day, '2026-12-31'); assert.equal(got.oi.today, true); assert.equal(n[0][0], '09:16'); assert.ok(n.length >= 104 && n.length <= 106, String(n.length));
  assert.equal(n[5][10], '2027-01-05+2027-01-12'); assert.equal(n[5][9], 25000); assert.ok(got.oi.levels.NIFTY.length > 4); assert.deepEqual(got.oi.walls.NIFTY.length, 2); assert.equal(got.tick.px.NIFTY.ltp, 25010); assert.ok(got.marks.NIFTY[3]);
  const len = n.length, b0 = n[len - 1][2]; now += 120000; F.st.oi = 1; await until(() => got.oi.rows.NIFTY.length > len, 'a live minute'); now += 60000; F.st.oi = 2; await until(() => got.oi.rows.NIFTY.length > len + 1, 'a second live minute');
  const r = got.oi.rows.NIFTY, last = r[r.length - 1], prev = r[r.length - 2]; assert.equal(last[2] - prev[2], 100 * 22, 'calls written at a flat price are bearish'); assert.ok(last[2] > b0);
  feed.ask('NIFTY'); await until(() => got.candles && got.candles.sym === 'NIFTY', 'candles'); assert.ok(got.candles.rows.length > 300);
  { const { Watcher } = require('../view/alerts'), o = [], W = new Watcher((a) => o.push(a)), row = (i, ce, pe) => [`10:${10 + i}`, 25000, ce, pe, 1, 1, 0, 50000, 50000, 25000, 'x'], P = (t, names, side) => ({ t, names, side, note: '', lines: [] });
    W.patterns('NIFTY', [P(1000, ['Hammer'], 'bull'), P(1300, ['Doji'], 'neutral'), P(100, ['Hammer'], 'bull')], 1310); W.patterns('NIFTY', [P(1000, ['Hammer'], 'bull')], 1330); assert.deepEqual(o.map((a) => a.title), ['NIFTY: Hammer at 00:16'], 'once, fresh and not a doji');
    o.length = 0; const rows = []; for (let i = 0; i < 24; i++) { rows.push(row(i, i < 12 ? 0 : (i - 11) * 900, i < 12 ? i * 900 : 9900)); W.oi('NIFTY', rows, i * 60); } assert.deepEqual(o.map((a) => a.title), ['NIFTY: OI turned bearish'], 'only the turn');
    o.length = 0; W.level('NIFTY', 25105, [[25100, 'PE wall'], [25110, 'S1'], [25140, 'BC']], 0); W.level('NIFTY', 25104, [[25100, 'PE wall']], 60); assert.deepEqual(o.map((a) => a.title), ['NIFTY is at put wall 25,100']); }
  { const { lean } = require('../view/alerts'); assert.equal(lean([]), ''); }
  assert.ok(feed.log.every((a) => !/\b(buy|sell)\b/i.test(a.title + a.text)));
  F.st.reject = true; await until(() => got.conn.c === 'login', 'asks for a new login'); assert.equal(feed.on, false);
  assert.deepEqual([...new Set(F.seen.map((x) => x.split('/').slice(0, 2).join('/')))].sort(), ['GET /instruments', 'GET /quote', 'POST /session']);
  console.log('engine checks passed,', F.seen.length, 'requests'); F.srv.close(); process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
