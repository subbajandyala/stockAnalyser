// Prices, OI and patterns for the view-only app, straight from Kite with the user's own key. Nothing is sent anywhere else.
'use strict';
const fs = require('fs'), path = require('path'), O = require('./oi'), { marks } = require('./patterns'), { Watcher } = require('./alerts');
const INDEX = { NIFTY: ['NSE:NIFTY 50', 256265, 'NFO'], SENSEX: ['BSE:SENSEX', 265, 'BFO'], BANKNIFTY: ['NSE:NIFTY BANK', 260105], VIX: ['NSE:INDIA VIX', 264969] };
const EACH = 5, IST = 19800000, sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (ms) => new Date(ms + IST).toISOString();                              // IST clock written as if it were UTC
const epoch = (s) => Date.parse(s.slice(0, 19) + 'Z') / 1000;

class Feed {
  constructor(kite, dir, emit, clock = Date.now) { Object.assign(this, { kite, dir, clock, gen: 0, on: false, hist: {}, ix: {}, lv: {}, px: {} }); this.emit = emit; this.watch = new Watcher((a) => this.note(a)); this.log = this.saved(); }
  saved() { try { return JSON.parse(fs.readFileSync(path.join(this.dir, 'alerts.json'), 'utf8')).slice(-200); } catch { return []; } }
  note(a) {
    const t = this.now(), x = { id: t.sec + '-' + this.log.length + a.title.length, ts: Math.floor(this.clock() / 1000), day: t.day, time: t.hm, label: a.side ? a.side === 'bull' ? 'BULLISH' : 'BEARISH' : 'LEVEL', group: a.side ? a.side === 'bull' ? 'buy' : 'sell' : 'wait', ...a, side: '' };
    this.log = [...this.log, x].slice(-200); try { fs.mkdirSync(this.dir, { recursive: true }); fs.writeFileSync(path.join(this.dir, 'alerts.json'), JSON.stringify(this.log)); } catch { /* shown, not kept */ } this.emit('alert', x);
  }
  now() { const s = iso(this.clock()); return { day: s.slice(0, 10), hm: s.slice(11, 16), full: s, sec: Date.parse(s) / 1000 }; }
  get open() { const { hm, day } = this.now(), w = new Date(day + 'T00:00Z').getUTCDay(); return w > 0 && w < 6 && hm >= '09:15' && hm < '15:30'; }
  stop() { this.gen++; this.on = false; }
  async start() {
    this.stop(); const g = this.gen, alive = () => g === this.gen; this.on = true; Object.assign(this, { hist: {}, ix: {}, lv: {}, px: {}, traded: null });
    const fail = (e) => { if (!alive()) return; if (e.login) { this.stop(); this.emit('conn', { c: 'login', text: 'Log in to Kite for today' }); } else this.emit('conn', { c: 'bad', text: 'Kite: ' + String(e.message).slice(0, 90) }); };
    this.emit('hello', { alerts: this.log }); this.emit('conn', { c: 'wait', text: 'Connecting' });
    const loop = async (first, every, f) => { await sleep(first); while (alive()) { let wait = every(); try { await f(alive); } catch (e) { fail(e); wait = Math.max(wait, 5000); } if (alive()) await sleep(wait); } };
    loop(0, () => this.open ? 2000 : 30000, (a) => this.quotes(a));
    loop(300, () => this.open ? 5000 : 60000, (a) => this.charts(a));
    loop(600, () => this.open ? 5000 : 60000, (a) => this.options(a));
  }

  async quotes(alive) {
    const legs = Object.values(this.ix).flatMap((x) => x.legs || []), q = await this.kite.get('/quote', [...Object.values(INDEX).map((v) => ['i', v[0]]), ...legs.map((l) => ['i', l.key])]);
    if (!alive()) return; const t = this.now();
    for (const n in INDEX) { const d = q[INDEX[n][0]]; if (d) { this.px[n] = { ltp: d.last_price, prev: d.ohlc.close, open: d.ohlc.open, high: d.ohlc.high, low: d.ohlc.low }; } }
    this.emit('conn', { c: 'ok', text: 'Live' });
    this.emit('tick', { px: this.px, feed: true, open: this.open, now: t.full.slice(11, 19), min: t.full.slice(0, 16) });
    let new_ = false;
    for (const n in this.ix) {
      const x = this.ix[n]; if (!x.rows || !this.px[n] || x.day !== t.day) continue;
      const per = new Map();
      for (const l of x.legs) { const d = q[l.key]; if (d) this.add(per, l, d.oi / l.lot, d.last_price); }
      if (!per.size) continue; x.per = per;
      if (!this.open || t.hm < '09:16' || (x.rows.length && x.rows[x.rows.length - 1][0] >= t.hm)) continue;
      O.classify(per, x.ref, x.acc); x.rows.push(this.row(x, t.hm, this.px[n].ltp, per)); new_ = true; this.watch.oi(n, x.rows, t.sec);
    }
    if (new_) this.sendOi();
  }
  add(per, l, oi, ltp) { const v = per.get(l.at); if (v) { v.oi += oi; if (l.near) v.ltp = ltp; } else per.set(l.at, { oi, ltp: l.near ? ltp : 0 }); }
  row(x, hm, spot, per) {
    let ce = 0, pe = 0; for (const [k, v] of per) if (k.endsWith('CE')) ce += v.oi; else pe += v.oi; const p = (t) => (per.get(x.center + '|' + t) || {}).ltp || 0;
    return [hm, spot, Math.round(x.acc.bear), Math.round(x.acc.bull), p('CE'), p('PE'), 0, ce, pe, x.center, x.used.join('+')];
  }
  sendOi() {
    const d = { day: '', today: false, rows: {}, levels: {}, walls: {}, bias: {} };
    for (const n in this.ix) {
      const x = this.ix[n], r = x.rows && x.rows[x.rows.length - 1]; if (!r) continue;
      const spot = (this.px[n] || {}).ltp || r[1], w = O.walls(x.per, spot);
      d.day = x.day; d.rows[n] = x.rows; d.bias[n] = O.bias(r[2], r[3]); if (w) d.walls[n] = w;
      d.levels[n] = O.ladder([...((this.lv[n] || {}).list || []), ...(w ? [[w[0], 'CE wall'], [w[1], 'PE wall']] : [])], spot);
    }
    if (!d.day) return; if (this.open && d.day === this.now().day) for (const n in d.levels) this.watch.level(n, (this.px[n] || {}).ltp || 0, d.levels[n], this.now().sec);
    d.today = d.day === this.now().day; this.emit('oi', d);
  }

  // —— charts ——
  async history(token, unit, days, oi) {
    const t = this.now(); return (await this.kite.get(`/instruments/historical/${token}/${unit}`, { from: iso(this.clock() - days * 86400000).slice(0, 10) + ' 09:15:00', to: t.full.slice(0, 19).replace('T', ' '), ...(oi ? { oi: 1 } : {}) })).candles;
  }
  async candles(n, keep) {
    const h = this.hist[n]; if (h && this.clock() - h.at < keep) return h.rows;
    const rows = (await this.history(INDEX[n][1], 'minute', 6)).map((c) => [epoch(c[0]), ...c.slice(1, 5)]).slice(-1500); this.hist[n] = { at: this.clock(), rows }; return rows;
  }
  async ask(n) { if (!this.on || !INDEX[n] || n === 'VIX') return; const g = this.gen; try { const rows = await this.candles(n, 60000); if (g === this.gen) this.emit('candles', { sym: n, rows }); } catch (e) { if (g === this.gen) this.emit('op_err', { op: 'candles', why: e.message }); } }
  async charts(alive) {                                                      // once a minute, a few seconds after the candle closes
    const t = this.now(), min = t.full.slice(0, 16); if (min === this.traded || (this.open && t.full.slice(17, 19) < '06')) return;
    const out = {};
    for (const n of ['NIFTY', 'SENSEX', 'BANKNIFTY']) { const rows = await this.candles(n, this.open ? 30000 : 600000); if (!alive()) return; out[n] = Object.fromEntries([1, 3, 5, 15].map((tf) => [tf, marks(rows, tf, t.sec)])); }
    this.traded = min; this.emit('marks', out); if (this.open) for (const n of ['NIFTY', 'SENSEX']) this.watch.patterns(n, out[n][5], t.sec);
  }

  // —— options ——
  async list(ex, day) {
    const f = path.join(this.dir, `options_${ex}.json`);
    try { const d = JSON.parse(fs.readFileSync(f, 'utf8')); if (d.day === day) return d.legs; } catch { /* not there yet */ }
    const lines = (await this.kite.get('/instruments/' + ex, null, true)).split('\n'), head = lines[0].trim().split(','), c = (n) => head.indexOf(n), legs = [];
    const [tok, ts, name, exp, st, lot, ty] = ['instrument_token', 'tradingsymbol', 'name', 'expiry', 'strike', 'lot_size', 'instrument_type'].map(c), want = Object.keys(INDEX).filter((n) => INDEX[n][2] === ex);
    for (const l of lines.slice(1)) { const r = l.trim().split(','), n = (r[name] || '').replace(/"/g, ''); if (want.includes(n) && (r[ty] === 'CE' || r[ty] === 'PE') && r[exp] >= day) legs.push([n, r[exp], +r[st], r[ty], r[ts], +r[tok], +r[lot] || 1]); }
    if (!legs.length) throw new Error('no option list for ' + ex);
    fs.mkdirSync(this.dir, { recursive: true }); fs.writeFileSync(f, JSON.stringify({ day, legs })); return legs;
  }
  async options(alive) {
    for (const n of ['NIFTY', 'SENSEX']) {
      const p = this.px[n]; if (!p) return;
      const today = this.now().day, x = this.ix[n];
      if (x && x.rows && x.asked === today && (x.day === today || !this.open || this.now().hm < '09:17')) {
        const i = x.strikes.indexOf(x.center), near = x.strikes.reduce((a, k) => Math.abs(k - p.ltp) < Math.abs(a - p.ltp) ? k : a);
        if (Math.abs(x.strikes.indexOf(near) - i) <= 4) { await this.levels(n, x.day); continue; }
      }
      await this.load(n, today, p.ltp, alive); if (!alive()) return; await this.levels(n, this.ix[n].day); if (!alive()) return; this.sendOi();
    }
  }
  // Rebuilds the day so far from Kite's 1-minute history, so opening the app at noon still shows the whole morning.
  async load(n, today, spot, alive) {
    const all = (await this.list(INDEX[n][2], today)).filter((l) => l[0] === n), used = O.expiries([...new Set(all.map((l) => l[1]))], today), mine = all.filter((l) => used.includes(l[1]));
    const strikes = [...new Set(mine.filter((l) => l[1] === used[0]).map((l) => l[2]))].sort((a, b) => a - b), center = strikes.reduce((a, k) => Math.abs(k - spot) < Math.abs(a - spot) ? k : a), i = strikes.indexOf(center);
    const pick = new Set(strikes.slice(Math.max(0, i - EACH), i + EACH + 1)), legs = mine.filter((l) => pick.has(l[2])).map((l) => ({ at: l[2] + '|' + l[3], near: l[1] === used[0], key: INDEX[n][2] + ':' + l[4], token: l[5], lot: l[6] }));
    const ix = await this.candles(n, 5000); if (!ix.length) throw new Error('no chart for ' + n);
    const last = ix[ix.length - 1][0], day = new Date(last * 1000).toISOString().slice(0, 10), from = Date.parse(day + 'T09:15:00Z') / 1000, spots = new Map(ix.filter((r) => r[0] >= from).map((r) => [r[0], r[4]]));
    let done = 0;
    for (const l of legs) {
      l.min = new Map((await this.history(l.token, 'minute', Math.min(6, Math.round((Date.parse(today) - Date.parse(day)) / 86400000)), true)).filter((c) => epoch(c[0]) >= from).map((c) => [epoch(c[0]), [c[6] / l.lot, c[4]]]));
      if (!alive()) return; if (++done % 4 === 0) this.emit('load', { sym: n, done, of: legs.length });
    }
    const x = { day, asked: today, used, strikes, center, legs, rows: [], ref: new Map(), acc: { bear: 0, bull: 0 }, per: new Map() }, held = new Map(), stop = this.open && day === today ? Math.floor(this.now().sec / 60) * 60 : last + 60;
    for (let t = from; t < stop && t <= last; t += 60) {
      const per = new Map();
      for (const l of legs) { const v = l.min.get(t) || held.get(l); if (v) { held.set(l, v); this.add(per, l, v[0], v[1]); } }
      if (!spots.has(t) || !per.size) continue;
      O.classify(per, x.ref, x.acc); x.per = per; x.rows.push(this.row(x, new Date((t + 60) * 1000).toISOString().slice(11, 16), spots.get(t), per));
    }
    legs.forEach((l) => delete l.min); this.ix[n] = x; this.emit('load', { sym: n, done: 1, of: 1 });
  }
  async levels(n, day) {
    const t = this.now(), slot = t.day + t.hm.slice(0, 4) + (t.hm[4] < '5' ? 0 : 5), z = this.lv[n] || (this.lv[n] = {}); if (z.slot === slot) return;
    if (z.day !== day) { const d = (await this.history(INDEX[n][1], 'day', 12)).filter((c) => c[0].slice(0, 10) < day).pop(); z.piv = d ? O.pivots(d[2], d[3], d[4]) : []; z.day = day; }
    const st = O.supertrend((await this.history(INDEX[n][1], '5minute', 6)).filter((c) => epoch(c[0]) + 300 <= t.sec).map((c) => [c[2], c[3], c[4]])); z.list = [...z.piv, ...(st ? [[st, 'ST5']] : [])]; z.slot = slot;
  }
}
module.exports = { Feed, INDEX };
