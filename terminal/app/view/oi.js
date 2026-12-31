// The OI sums, walls and price levels, worked out the same way as scripts/oi_trend_bot.py. All amounts are in lots.
'use strict';
const weightless = 0.5;                                        // long unwinding counts half: no fresh sellers behind it
// legs: Map key "strike|CE" → { oi, ltp }. ref and acc keep the running state of the day.
function classify(per, ref, acc) {
  for (const [key, v] of per) {
    const r = ref.get(key); if (!r || !v.ltp) { ref.set(key, [v.oi, v.ltp]); continue; }
    const d = v.oi - r[0], p = v.ltp - r[1]; if (Math.abs(d) < 1e-9) continue;
    ref.set(key, [v.oi, v.ltp]); const ce = key.endsWith('CE');
    if (d > 0) acc[(p <= 0) === ce ? 'bear' : 'bull'] += d;           // calls written or puts bought; puts written or calls bought
    else if (p > 0) acc[ce ? 'bull' : 'bear'] -= d;                   // sellers buying back
    else if (p < 0) acc[ce ? 'bear' : 'bull'] -= d * weightless;      // buyers leaving
  }
}
function bias(bear, bull) { const t = Math.abs(bear) + Math.abs(bull), d = t ? (bull - bear) / t * 100 : 0; return { bias: d >= 20 ? 'BULLISH' : d <= -20 ? 'BEARISH' : 'NEUTRAL', diff: Math.round(d) }; }
function walls(per, spot) {
  let c = null, p = null;
  for (const [key, v] of per) {
    const [s, t] = key.split('|'), k = +s;
    if (t === 'CE' && k >= spot && (!c || v.oi > c[0] || (v.oi === c[0] && k > c[1]))) c = [v.oi, k];
    if (t === 'PE' && k <= spot && (!p || v.oi > p[0] || (v.oi === p[0] && k > p[1]))) p = [v.oi, k];
  }
  return c && p ? [c[1], p[1]] : null;
}
function expiries(list, day) { const x = list.filter((e) => e >= day).sort(); return (x[0] === day ? x.slice(1) : x).slice(0, 2); }

function pivots(h, l, c) {
  const p = (h + l + c) / 3, b = (h + l) / 2, t = 2 * p - b, r = h - l;
  return [[p, 'P'], [Math.min(b, t), 'BC'], [Math.max(b, t), 'TC'], [2 * p - l, 'R1'], [p + r, 'R2'], [h + 2 * (p - l), 'R3'], [2 * p - h, 'S1'], [p - r, 'S2'], [l - 2 * (h - p), 'S3'], [h, 'PDH'], [l, 'PDL']];
}
function supertrend(bars, n = 10, mult = 3) {
  if (bars.length < n + 2) return null;
  let atr = null, fu, fl, st, pc = null;
  for (const [h, l, c] of bars) {
    const tr = pc === null ? h - l : Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)); atr = atr === null ? tr : (atr * (n - 1) + tr) / n;
    const mid = (h + l) / 2, ub = mid + mult * atr, lb = mid - mult * atr;
    if (pc === null) { fu = ub; fl = lb; st = ub; } else {
      const nu = ub < fu || pc > fu ? ub : fu, nl = lb > fl || pc < fl ? lb : fl;
      st = st === fu ? (c <= nu ? nu : nl) : (c >= nl ? nl : nu); fu = nu; fl = nl;
    }
    pc = c;
  }
  return st;
}
function ladder(levels, spot) {
  const out = [];
  for (const [x, n] of levels.filter((l) => l[0]).sort((a, b) => a[0] - b[0])) {
    const z = out[out.length - 1]; if (z && x - z[0] < spot * 0.0004) out[out.length - 1] = [(z[0] + x) / 2, z[1] + '/' + n]; else out.push([x, n]);
  }
  return out.map(([v, n]) => [Math.round(v), n]);
}
module.exports = { classify, bias, walls, expiries, pivots, supertrend, ladder };
