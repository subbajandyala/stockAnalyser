// The candle and chart patterns of scripts/pattern_bot.py, for the view-only app. test/patterns.js checks both give the same answer.
'use strict';
const parts = (b) => [b.h - b.l, Math.abs(b.c - b.o), b.h - Math.max(b.o, b.c), Math.min(b.o, b.c) - b.l];
const n1 = (v) => v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const at = ([t1, v1], [t2, v2], i) => t2 !== t1 ? v1 + (v2 - v1) * (i - t1) / (t2 - t1) : v2;
const least = (a) => a.reduce((x, y) => y[1] < x[1] ? y : x), most = (a) => a.reduce((x, y) => y[1] > x[1] ? y : x);

function avgRange(b, i, n = 20) {
  const r = b.slice(Math.max(0, i - n), i).map((x) => x.h - x.l);
  return r.length ? r.reduce((a, v) => a + v, 0) / r.length : b[i].h - b[i].l;
}
function trendBefore(b, i, ar, n = 6) {
  if (i - 1 - n < 0) return 'flat';
  const d = b[i - 1].c - b[i - 1 - n].c; return d <= -ar ? 'down' : d >= ar ? 'up' : 'flat';
}

function candlePatterns(bars, i) {
  const b = bars[i], ar = avgRange(bars, i), [rng, body, up, lo] = parts(b), out = [];
  if (rng < 0.3 * ar || rng <= 0) return out;
  const tr = trendBefore(bars, i, ar), green = b.c > b.o;
  if (body <= 0.1 * rng) {
    if (up <= 0.1 * rng && lo >= 0.6 * rng) out.push(['Dragonfly doji', tr === 'down' ? 'bull' : 'neutral']);
    else if (lo <= 0.1 * rng && up >= 0.6 * rng) out.push(['Gravestone doji', tr === 'up' ? 'bear' : 'neutral']);
    else if (up >= 0.3 * rng && lo >= 0.3 * rng && rng >= 1.2 * ar) out.push(['Long-legged doji', 'neutral']);
    else out.push(['Doji', 'neutral']);
  } else if (lo >= 2 * body && up <= 0.3 * body + 0.1 * rng) {
    if (tr === 'down') out.push(['Hammer', 'bull']); else if (tr === 'up') out.push(['Hanging man', 'bear']);
  } else if (up >= 2 * body && lo <= 0.3 * body + 0.1 * rng) {
    if (tr === 'up') out.push(['Shooting star', 'bear']); else if (tr === 'down') out.push(['Inverted hammer', 'bull']);
  }
  if (i >= 1) {
    const p = bars[i - 1], pbody = parts(p)[1], pgreen = p.c > p.o;
    if (green && !pgreen && body > pbody && b.c >= p.o && b.o <= p.c && tr === 'down' && body >= 0.5 * ar) out.push(['Bullish engulfing', 'bull']);
    if (!green && pgreen && body > pbody && b.c <= p.o && b.o >= p.c && tr === 'up' && body >= 0.5 * ar) out.push(['Bearish engulfing', 'bear']);
  }
  if (i >= 2) {
    const a = bars[i - 2], abody = parts(a)[1], [mrng, mbody] = parts(bars[i - 1]), mid = (a.o + a.c) / 2, doji = mrng > 0 && mbody <= 0.1 * mrng;
    if (abody >= 0.8 * ar && mbody <= 0.35 * abody && body >= 0.5 * ar) {
      if (a.c < a.o && green && b.c > mid) out.push([doji ? 'Morning doji star' : 'Morning star', 'bull']);
      if (a.c > a.o && !green && b.c < mid) out.push([doji ? 'Evening doji star' : 'Evening star', 'bear']);
    }
  }
  const from = Math.max(0, i - 3); let lj = -1, hj = -1;
  for (let j = from; j < i; j++) { if (lj < 0 || bars[j].l < bars[lj].l) lj = j; if (hj < 0 || bars[j].h >= bars[hj].h) hj = j; }
  if (lj >= 0) {
    const lv = bars[lj].l, before = Math.max(...bars.slice(Math.max(0, lj - 4), lj + 1).map((x) => x.h));
    if (before - lv >= 2.5 * ar && b.c - lv >= 2 * ar && b.c > bars[i - 1].c && bars.slice(lj + 1, i).every((x) => x.l > lv)) out.push(['V-bottom', 'bull']);
  }
  if (hj >= 0) {
    const hv = bars[hj].h, before = Math.min(...bars.slice(Math.max(0, hj - 4), hj + 1).map((x) => x.l));
    if (hv - before >= 2.5 * ar && hv - b.c >= 2 * ar && b.c < bars[i - 1].c && bars.slice(hj + 1, i).every((x) => x.h < hv)) out.push(['Spike top', 'bear']);
  }
  return out;
}

function swings(b, upto, k) {
  const hs = [], ls = [];
  for (let j = k; j <= upto - k; j++) {
    const w = b.slice(j - k, j + k + 1);
    if (b[j].h === Math.max(...w.map((x) => x.h)) && b[j].h > b[j - 1].h) hs.push([j, b[j].h]);
    if (b[j].l === Math.min(...w.map((x) => x.l)) && b[j].l < b[j - 1].l) ls.push([j, b[j].l]);
  }
  return [hs, ls];
}

// → [name, side, note, key]
function chartPatterns(b, i) {
  let [hs, ls] = swings(b, i, 2); hs = hs.filter((x) => i - x[0] <= 40); ls = ls.filter((x) => i - x[0] <= 40);
  const c = b[i].c, pc = b[i - 1].c, tol = c * 0.06 / 100, out = [], up = (n, p) => c > n && pc <= p, dn = (n, p) => c < n && pc >= p;
  const between = (l, a, z) => l.filter((x) => a < x[0] && x[0] < z);
  if (hs.length >= 2) {
    const [[a, ha], [z, hb]] = hs.slice(-2), m = between(ls, a, z);
    if (Math.abs(ha - hb) <= tol && m.length && i - z <= 10) { const n = least(m); if (Math.min(ha, hb) - n[1] >= 3 * tol && dn(n[1], n[1])) out.push(['Double top', 'bear', `tops ${n1(ha)} / ${n1(hb)} · neckline ${n1(n[1])} broken`, ['DT', a, z]]); }
  }
  if (ls.length >= 2) {
    const [[a, la], [z, lb]] = ls.slice(-2), m = between(hs, a, z);
    if (Math.abs(la - lb) <= tol && m.length && i - z <= 10) { const n = most(m); if (n[1] - Math.max(la, lb) >= 3 * tol && up(n[1], n[1])) out.push(['Double bottom', 'bull', `bottoms ${n1(la)} / ${n1(lb)} · neckline ${n1(n[1])} broken`, ['DB', a, z]]); }
  }
  if (hs.length >= 3) {
    const [[a, ha], [m, hb], [d, hd]] = hs.slice(-3), l1 = between(ls, a, m), l2 = between(ls, m, d);
    if (hb > Math.max(ha, hd) + tol && Math.abs(ha - hd) <= 3 * tol && l1.length && l2.length && i - d <= 10) {
      const p = least(l1), q = least(l2); if (dn(at(p, q, i), at(p, q, i - 1))) out.push(['Head & shoulders', 'bear', `head ${n1(hb)} · shoulders ${n1(ha)} / ${n1(hd)} · neckline ${n1(at(p, q, i))} broken`, ['HS', a, m, d]]);
    }
  }
  if (ls.length >= 3) {
    const [[a, la], [m, lb], [d, ld]] = ls.slice(-3), h1 = between(hs, a, m), h2 = between(hs, m, d);
    if (lb < Math.min(la, ld) - tol && Math.abs(la - ld) <= 3 * tol && h1.length && h2.length && i - d <= 10) {
      const p = most(h1), q = most(h2); if (up(at(p, q, i), at(p, q, i - 1))) out.push(['Inverse head & shoulders', 'bull', `head ${n1(lb)} · shoulders ${n1(la)} / ${n1(ld)} · neckline ${n1(at(p, q, i))} broken`, ['IHS', a, m, d]]);
    }
  }
  if (hs.length >= 2 && ls.length >= 2) {
    const [H1, H2] = hs.slice(-2), [L1, L2] = ls.slice(-2);
    if (H2[0] - H1[0] >= 3 && L2[0] - L1[0] >= 3 && i > Math.max(H2[0], L2[0])) {
      const dh = H2[1] - H1[1], dl = L2[1] - L1[1], fh = Math.abs(dh) <= tol, fl = Math.abs(dl) <= tol;
      const kind = fh && fl ? 'Rectangle' : fh && dl > tol ? 'Ascending triangle' : fl && dh < -tol ? 'Descending triangle' : dh < -tol && dl > tol ? 'Symmetrical triangle'
        : dh > tol && dl > tol ? 'Rising channel' : dh < -tol && dl < -tol ? 'Falling channel' : null;
      if (kind) {
        const U = (x) => fh ? Math.max(H1[1], H2[1]) : at(H1, H2, x), D = (x) => fl ? Math.min(L1[1], L2[1]) : at(L1, L2, x), key = [kind, H1[0], H2[0], L1[0], L2[0]];
        if (U(i) > D(i) && up(U(i), U(i - 1))) out.push([`${kind} breakout ↑`, 'bull', `closed ${n1(c)} above the upper line ${n1(U(i))} (lower line ${n1(D(i))})`, [...key, 'up']]);
        else if (U(i) > D(i) && dn(D(i), D(i - 1))) out.push([`${kind} breakdown ↓`, 'bear', `closed ${n1(c)} below the lower line ${n1(D(i))} (upper line ${n1(U(i))})`, [...key, 'dn']]);
      }
    }
  }
  return out;
}

const r2 = (v) => Math.round(v * 100) / 100;
function patternLines(b, i, key) {
  const hi = (j) => [j, b[j].h], lo = (j) => [j, b[j].l], seg = (p, q) => [b[p[0]].t, r2(p[1]), b[q[0]].t, r2(q[1])];
  const span = (f, x, y) => { const o = []; for (let j = x + 1; j < y; j++) o.push(f(j)); return o; };
  if (key[0] === 'DT' || key[0] === 'DB') {
    const top = key[0] === 'DT' ? hi : lo, m = (key[0] === 'DT' ? least : most)(span(key[0] === 'DT' ? lo : hi, key[1], key[2]));
    return [seg(top(key[1]), top(key[2])), seg(m, [i, m[1]])];
  }
  if (key[0] === 'HS' || key[0] === 'IHS') {
    const s = key[0] === 'HS', top = s ? hi : lo, f = s ? lo : hi, neck = s ? least : most, [, a, h, d] = key, p = neck(span(f, a, h)), q = neck(span(f, h, d));
    return [seg(top(a), top(h)), seg(top(h), top(d)), seg(p, [i, at(p, q, i)])];
  }
  const [, h1, h2, l1, l2] = key;
  return [seg(hi(h1), [i, at(hi(h1), hi(h2), i)]), seg(lo(l1), [i, at(lo(l1), lo(l2), i)])];
}

// rows = [[epoch, o, h, l, c]] of 1 minute; patterns on the closed tf-minute candles of the last two days
function marks(rows, tf, upto) {
  const by = new Map();
  for (const [t, o, h, l, c] of rows) { const k = t - t % (tf * 60), x = by.get(k); if (x) { x.h = Math.max(x.h, h); x.l = Math.min(x.l, l); x.c = c; } else by.set(k, { t: k, o, h, l, c }); }
  const b = [...by.values()].sort((x, y) => x.t - y.t).filter((x) => x.t + tf * 60 <= upto), dayOf = (x) => Math.floor(x.t / 86400);
  const days = [...new Set(b.map(dayOf))].slice(-2), out = [], seen = new Set(), last = {};
  for (let i = 6; i < b.length; i++) {
    if (!days.includes(dayOf(b[i]))) continue;
    const w = b.slice(Math.max(0, i - 70), i + 1), wi = w.length - 1, m = { t: b[i].t, names: [], side: 'neutral', bot: false, note: '', lines: [] };
    for (const [n, s, d, key] of [...candlePatterns(w, wi), ...chartPatterns(w, wi)]) {
      if (n === 'V-bottom' || n === 'Spike top') { const prev = last[n] || 0; last[n] = b[i].t; if (b[i].t - prev <= 3 * tf * 60) continue; }
      if (key) { const id = JSON.stringify(key.map((x) => typeof x === 'number' ? w[x].t : x)); if (seen.has(id)) continue; seen.add(id); m.lines.push(...patternLines(w, wi, key)); m.note = d; }
      m.names.push(n); if (s !== 'neutral') m.side = s;
    }
    if (m.names.length) out.push(m);
  }
  return out;
}
module.exports = { marks };
