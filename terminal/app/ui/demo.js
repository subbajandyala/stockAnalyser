// Made-up numbers, so the app can be tried before it is connected. Nothing here comes from a real account.
window.startDemo = function (emit) {
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5;
  const day = '2026-01-15', t0 = Date.parse(day + 'T09:15:00Z') / 1000, mins = 142;
  const base = { NIFTY: [25210, 7], SENSEX: [82120, 23], BANKNIFTY: [58440, 19] }, hist = {}, prev = {}, spots = {};
  for (const s in base) {
    let p = base[s][0]; prev[s] = p - base[s][1] * 6; hist[s] = []; const k = base[s][1];
    for (let i = 0; i <= mins; i++) {
      const drift = i < 45 ? 0.45 : i < 95 ? -0.4 : 0.22, o = p, c = p + (rnd() * 2 + drift) * k;
      hist[s].push([t0 + i * 60, o, Math.max(o, c) + Math.abs(rnd()) * k, Math.min(o, c) - Math.abs(rnd()) * k, c]); p = c;
    }
    spots[s] = p;
  }
  const hm = (i) => new Date((t0 + i * 60) * 1000).toISOString().slice(11, 16), rows = {};
  for (const s of ['NIFTY', 'SENSEX']) {
    let ce = 0, pe = 0; rows[s] = [];
    for (let i = 1; i <= mins; i++) {
      ce += (i < 45 ? 1500 : i < 95 ? 9500 : 3800) * (1 + rnd()); pe += (i < 45 ? 7200 : i < 95 ? 2600 : 7900) * (1 + rnd());
      rows[s].push([hm(i), hist[s][i][4], ce, pe, 180, 120, hist[s][i][4] + 60, 900000, 820000, 0, '']);
    }
  }
  const r = Math.round, n = spots.NIFTY, x = spots.SENSEX, step = (v, k, d) => (Math.floor(v / k) + d) * k;
  const levels = { NIFTY: [[r(n - 31), 'Pivot'], [r(n - 78), 'S1'], [r(n + 42), 'R1'], [step(n, 100, 2), 'CE wall']],
    SENSEX: [[r(x - 96), 'Pivot'], [r(x - 240), 'S1'], [r(x + 130), 'R1'], [step(x, 500, 2), 'CE wall']] };
  emit('hello', { version: 'demo', alerts: [
    { id: 'z', ts: 1, day, time: '09:58', sev: 1, bot: 'Hammer scan', label: 'WAIT', group: 'wait', side: '', title: 'Top: DEMOSTOCK, 15m AROON Down 92.9', text: '3 Nifty 500 stocks near the day high' },
    { id: 'a', ts: 2, day, time: '10:41', sev: 1, bot: 'OI bot', label: 'NOT BOUGHT', group: 'wait', side: 'PE', title: 'NOT BOUGHT — NIFTY PE signal', text: 'BUY PE — NIFTY 25200 PE @ ₹118.4\nno order — funds ₹2,150 < 1 lot' },
    { id: 'b', ts: 3, day, time: '11:12', sev: 2, bot: 'OI bot', label: 'BUY', group: 'buy', side: 'CE', title: 'SENSEX BUY CE — candle + OI', text: 'BUY CE — SENSEX 82100 CE @ ₹412\nwhy: Strong bull candle 11:09 (1.6× normal)\nstop: premium ₹371 (−10%)\norder ✓ BUY 2 lots (40) @ ₹412.5' },
    { id: 'd', ts: 4, day, time: '11:21', sev: 2, bot: 'OI bot', label: 'SELL', group: 'sell', side: 'CE', title: 'LOT 1 SENSEX CE — +8% · 1 of 2 lots', text: 'entry 11:12 ₹412.5 → now ₹446 (+8%)\nwhy: premium up 8%\norder ✓ SELL 20 @ ₹445.6' },
    { id: 'c', ts: 5, day, time: '11:29', sev: 3, bot: 'Terminal', label: 'CHECK', group: 'check', side: '', title: 'NIFTY DEMO 25300 CE', text: 'no stop loss' }] });
  emit('oi', { day, today: true, rows, levels, walls: { NIFTY: [step(n, 100, 2), step(n, 100, -1)], SENSEX: [step(x, 500, 2), step(x, 500, -1)] },
    bias: { NIFTY: { bias: 'NEUTRAL', diff: 4 }, SENSEX: { bias: 'BULLISH', diff: 23 } } });
  emit('feed', [
    { kind: 'signal', sym: 'NIFTY', side: 'PE', time: '10:41', strike: '25200', prem: 118.4, title: 'NIFTY 25200 PE', text: 'Strong bear candle 10:39 (1.5× normal)', status: 'no order — funds ₹2,150 < 1 lot' },
    { kind: 'skip', sym: 'NIFTY', side: 'CE', time: '10:58', title: 'NIFTY CE skipped', text: 'at the resistance wall 25300' },
    { kind: 'skip', sym: 'SENSEX', side: '', time: '11:03', title: 'SENSEX Bullish engulfing 11:00 (1.3× normal)', text: '3-min OI not clear' },
    { kind: 'signal', sym: 'SENSEX', side: 'CE', time: '11:12', strike: '82100', prem: 412, title: 'SENSEX 82100 CE', text: 'Strong bull candle 11:09 (1.6× normal)', status: 'order ✓ BUY 2 lots (40) @ ₹412.5' }]);
  const bots = [['oi', 'OI bot', 'NIFTY and SENSEX, candle + 3-min OI entry', 'ok', 'on'], ['pulse', 'NIFTY Pulse', 'NIFTY 5-min pullbacks', 'ok', 'off'],
    ['chart', 'Chart bot', '3-min candles', 'ok', 'off'], ['oimon', 'OI monitor', 'All F&O stocks', 'late', 'off'], ['gamma', 'Gamma bot', 'Expiry day only', 'idle', 'none']]
    .map(([id, name, what, state, orders]) => ({ id, name, what, state, orders, age: state === 'late' ? 17 : 0.6 }));
  emit('bots', bots);
  let ce = 431, i = 0;
  const pos = () => {
    const a = { ts: 'SENSEX DEMO 82100 CE', product: 'MIS', qty: 40, avg: 412.5, ltp: ce, pnl: (ce - 412.5) * 40, value: ce * 40, stop: 350.6, peak: 446, days: 7, warn: [] };
    const b = { ts: 'NIFTY DEMO 25300 CE', product: 'NRML', qty: 130, avg: 141, ltp: 112.3, pnl: -28.7 * 130, value: 112.3 * 130, stop: null, peak: 158, days: 1,
      warn: [['no_stop', 3, 'no stop loss'], ['loss', 2, 'down 20% from your buy price'], ['expiry', 2, 'expires tomorrow']] };
    emit('pos', { rows: [b, a, { ts: 'NIFTY DEMO 25200 PE', product: 'MIS', qty: 0, avg: 0, ltp: 96, pnl: 1240, value: 0, stop: null, warn: [] }], warns: [],
      orders: [{ time: '11:12', ts: 'SENSEX DEMO 82100 CE', side: 'BUY', qty: 40, price: 412.5, status: 'COMPLETE', tag: 'oitrend' }, { time: '11:12', ts: 'SENSEX DEMO 82100 CE', side: 'SELL', qty: 40, price: 333, status: 'TRIGGER PENDING', tag: 'oitrend' }],
      rejected: [{ ts: 'NIFTY DEMO 25200 PE', side: 'SELL', n: 4, last: '10:22', why: 'Insufficient funds' }], n_rejected: 4, funds: 2150, pnl: a.pnl + b.pnl + 1240, at: '11:37:00' });
  };
  const plan = (agree) => emit('plan', {
    SENSEX: agree ? { state: 'CE', head: 'Bullish: candle and OI agree', text: 'This is the setup for a call (CE) buy.', steps: [{ ok: true, text: 'Strong bull candle at 11:36, 1.5× normal size' }, { ok: true, text: 'Bullish: bullish +21,400, bearish +3,100 lots in 3 min' }, { ok: true, text: `Call wall ${num(step(x, 500, 2))} is ${num(step(x, 500, 2) - x)} points away` }] }
      : { state: 'wait', head: 'Waiting for a strong candle', text: 'OI is bullish. A strong bull candle would complete the signal.', steps: [{ ok: null, text: 'No strong candle yet. The 11:36 candle is 0.7× normal size' }, { ok: true, text: 'Bullish: bullish +21,400, bearish +3,100 lots in 3 min' }, { ok: true, text: `Call wall ${num(step(x, 500, 2))} is ${num(step(x, 500, 2) - x)} points away` }] },
    NIFTY: { state: 'wait', head: 'Candle is bearish, OI does not agree', text: 'OI is not clear, so the bot stays out.', steps: [{ ok: true, text: 'Strong bear candle at 11:36, 1.3× normal size' }, { ok: false, text: 'Not clear: bullish +9,800, bearish +12,300 lots in 3 min' }, { ok: true, text: `Put wall ${num(step(n, 100, -1))} is ${num(n - step(n, 100, -1))} points away` }] } });
  const marks = {};
  for (const s in hist) {
    marks[s] = {};
    for (const tf of [3, 5, 10, 15]) {
      const b = agg(hist[s], tf).slice(0, -1), out = [];
      for (let k = 6; k < b.length; k++) {
        const c = b[k], p = b[k - 1], r = c.high - c.low, d = c.close - c.open, avg = b.slice(k - 6, k).reduce((a, q) => a + q.high - q.low, 0) / 6, m = { t: c.time, names: [], side: d > 0 ? 'bull' : 'bear', bot: false, note: '', lines: [], size: Math.round(r / avg * 10) / 10 };
        const g = d > 0 ? p.close < p.open && c.close > p.open : p.close > p.open && c.close < p.open;
        if (g && Math.abs(d) > 0.5 * r) m.names.push(d > 0 ? 'Bullish engulfing' : 'Bearish engulfing');
        else if (Math.abs(d) < 0.1 * r) { m.names.push('Doji'); m.side = 'neutral'; }
        else if (b[k - 4].close > c.close && Math.min(c.open, c.close) - c.low > 1.6 * Math.abs(d)) { m.names.push('Hammer'); m.side = 'bull'; }
        else if (Math.abs(d) > 0.7 * r && r > 1.15 * avg) m.names.push(d > 0 ? 'Strong bull candle' : 'Strong bear candle');
        if (tf === 3 && r > 1.15 * avg && r < 2 * avg && /ngulf|Strong/.test(m.names[0] || '')) m.bot = true;
        if (m.names.length) out.push(m);
      }
      const q = b.slice(-40, -8), h = q.slice(0, 12).reduce((a, c) => c.high > a.high ? c : a), l = q.slice(0, 12).reduce((a, c) => c.low < a.low ? c : a), e = b[b.length - 1], w = h.high - l.low;     // a made-up squeeze
      if (tf === 5) out.push({ t: e.time, names: ['Squeeze forming'], side: 'neutral', bot: false, note: '', lines: [], state: 'forming', sq: [[h.time, h.high, e.time, l.low + w * 0.7], [l.time, l.low, e.time, l.low + w * 0.35]] });
      marks[s][tf] = out.filter((m) => m.sq || tf !== 5 || m.t !== e.time);
    }
  }
  emit('marks', marks);
  emit('mood', { day, at: '11:30', grade: 1, pts: 49, big: 75, chance: 10 });
  const tick = () => {
    if (i % 10 === 0) plan(i % 20 === 0);
    for (const s in spots) spots[s] += rnd() * base[s][1] * 0.4;
    ce += rnd() * 3; if (i % 4 === 0) pos();
    const now = new Date((t0 + mins * 60 + i++) * 1000).toISOString(), px = { VIX: { ltp: 12.68, prev: 13.1 } };
    for (const s in spots) px[s] = { ltp: spots[s], prev: prev[s] };
    emit('tick', { px, feed: true, open: true, now: now.slice(11, 19), min: now.slice(0, 16) });
  };
  tick(); const id = setInterval(tick, 1000);
  return { send(m) {
    if (m.op === 'candles') emit('candles', { sym: m.sym, rows: hist[m.sym] });
    if (m.op === 'stop_all') { bots[0].orders = 'stopped'; emit('did', ['OI bot: no new buys, exits still work']); emit('bots', bots); }
    if (m.op === 'resume_oi') { bots[0].orders = 'on'; emit('did', ['OI bot: new buys are on again']); emit('bots', bots); }
  }, close() { clearInterval(id); } };
};
