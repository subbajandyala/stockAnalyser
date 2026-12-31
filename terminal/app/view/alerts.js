// What this laptop noticed by itself: a pattern, an OI turn, a price level. It describes; it never says buy or sell.
'use strict';
const word = { bull: 'bullish', bear: 'bearish' }, mins = (hm) => +hm.slice(0, 2) * 60 + +hm.slice(3), whole = (v) => Math.round(v).toLocaleString('en-IN');
// The bot's own rule for "OI of the last 3 minutes leans one way". rows as in feed.js
function lean(rows, win = 3) {
  const a = rows[rows.length - 1]; if (!a) return '';
  for (let i = rows.length - 2; i >= 0; i--) {
    const b = rows[i], gap = mins(a[0]) - mins(b[0]); if (gap < win) continue; if (gap > win + 2 || b[9] !== a[9] || b[10] !== a[10]) return '';
    const bear = a[2] - b[2], bull = a[3] - b[3], need = (a[7] + a[8]) * 0.005 * win / 15;
    return bull - bear >= need && (bear <= 0 || bull >= 2 * bear) ? 'bull' : bear - bull >= need && (bull <= 0 || bear >= 2 * bull) ? 'bear' : '';
  }
  return '';
}
class Watcher {
  constructor(say) { this.say = say; this.done = new Map(); this.side = {}; }
  once(key, now, gap) { if (now - (this.done.get(key) ?? -1e9) < gap) return false; this.done.set(key, now); return true; }
  // 5-minute candles only: the shorter ones fire too often to be useful
  patterns(n, list, now) {
    for (const m of list) {
      const names = m.names.filter((x) => !/doji$/i.test(x)), end = m.t + 300;
      if (!names.length || m.side === 'neutral' || now < end || now - end > 180 || !this.once(`p|${n}|${m.t}`, now, 86400)) continue;
      this.say({ bot: 'Pattern', side: m.side, sev: 2, title: `${n}: ${names.join(' + ')} at ${new Date(m.t * 1000).toISOString().slice(11, 16)}`, text: `5-minute candle, ${word[m.side]}${m.note ? '. ' + m.note : ''}` });
    }
  }
  // two scans in a row on the other side, at most one alert per index in 10 minutes
  oi(n, rows, now) {
    const s = lean(rows); if (!s || s === this.side[n] || lean(rows.slice(0, -1)) !== s) return;
    const first = this.side[n] === undefined; if (!first && !this.once('o|' + n, now, 600)) return; this.side[n] = s; if (first) { this.once('o|' + n, now, 0); return; }
    this.say({ bot: 'OI', side: s, sev: 2, title: `${n}: OI turned ${word[s]}`, text: `Last 3 minutes, ${n} at ${whole(rows[rows.length - 1][1])}` });
  }
  level(n, spot, levels, now) {
    for (const [v, name] of levels) {
      if (Math.abs(v - spot) > spot * 0.0005 || !/(wall|\bPDH\b|\bPDL\b|\bP\b|\bBC\b|\bTC\b)/.test(name) || !this.once(`l|${n}|${name}`, now, 2700)) continue;
      this.say({ bot: 'Level', side: '', sev: 1, title: `${n} is at ${name.replace('CE wall', 'call wall').replace('PE wall', 'put wall')} ${whole(v)}`, text: `Price ${whole(spot)}. It can turn here or break through` });
    }
  }
}
module.exports = { Watcher, lean };
