'use strict';
const $ = (id) => document.getElementById(id);
const el = (tag, cls, ...kids) => { const n = document.createElement(tag); if (cls) n.className = cls; n.append(...kids.filter((k) => k != null && k !== false)); return n; };
const fill = (n, ...kids) => { n.replaceChildren(...kids.filter(Boolean)); return n; };
const num = (v, d = 0) => v == null || isNaN(v) ? '–' : Number(v).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d });
const rs = (v, d = 0) => v == null ? '–' : (v < 0 ? '−₹' : '₹') + num(Math.abs(v), d);
const sgn = (v, f) => (v > 0 ? '+' : v < 0 ? '−' : '') + f(Math.abs(v));
const lakh = (v) => sgn(v / 1e5, (a) => a.toFixed(2)) + ' L';
const tone = (v) => v > 0 ? 'up' : v < 0 ? 'dn' : 'mut';

const S = { page: 'desk', sym: 'SENSEX', tf: 5, oisym: 'SENSEX', sigsym: 'SENSEX', plan: null, alf: 'all', marks: {}, pat: localStorage.pat || 'all', side: 'pat', pick: 0, seen: +localStorage.seen || 0, newFrom: 0, open: new Set(), cfg: {}, tick: null, oi: null, feed: [], pos: null, bots: [], alerts: [], candles: {}, err: {}, conn: 'off', demo: false };
let link = null, retry = null, retryMs = 1000, askedStop = false;

// ── navigation ──
const PAGES = [['desk', 'Live desk'], ['sig', 'OI + Chart'], ['al', 'Alerts'], ['pos', 'Positions'], ['oi', 'OI live'], ['bots', 'Bots'], ['set', 'Settings']];
// View edition (S.cfg.view): the same screens without positions, bots, alerts or buttons; data comes from the user's own Kite key.
const VIEW = ['desk', 'sig', 'al', 'oi', 'set'], TITLE = () => S.cfg.view ? 'MarketPulse View' : 'MarketPulse Terminal';
const unread = () => S.demo && !S.alerts.length ? 0 : S.alerts.filter((a) => (a.ts || 0) > S.seen).length;
function visit() { S.newFrom = S.newFrom || S.seen; S.seen = Math.max(S.seen, ...S.alerts.map((a) => a.ts || 0)); if (!S.demo) localStorage.seen = S.seen; }
function go(p) { if (p === 'al' && S.page !== 'al') { S.newFrom = 0; visit(); }
  S.page = p; document.querySelectorAll('.page').forEach((x) => x.classList.toggle('on', x.id === 'p-' + p)); nav(); render(); }
function nav() {
  const n = S.pos ? S.pos.rows.filter((r) => r.warn.some((w) => w[1] >= 3)).length : 0;
  const u = unread(); document.title = (u ? `(${u} new) ` : '') + TITLE();
  fill($('nav'), ...PAGES.filter(([id]) => !S.cfg.view || VIEW.includes(id)).map(([id, name]) => { const b = el('button', S.page === id ? 'on' : '', name); if (id === 'pos' && n) b.append(el('span', 'badge', String(n))); if (id === 'al' && u) b.append(el('span', 'badge new', (u > 99 ? '99+' : u) + ' new')); b.onclick = () => go(id); return b; }));
}
const seg = (node, list, cur, set) => fill(node, ...list.map(([v, t]) => { const b = el('button', v === cur ? 'on' : '', t); b.onclick = () => set(v); return b; }));

// ── connection ──
function setConn(c, text) { S.conn = c; const n = $('conn'); n.className = 'conn ' + (c === 'ok' ? 'ok' : c === 'demo' ? 'demo' : c === 'off' ? '' : 'bad'); n.lastChild.textContent = text; }
function disconnect() { clearTimeout(retry); if (link) { const l = link; link = null; l.close(); } }
function connect() {
  disconnect(); if (S.demo) S.seen = +localStorage.seen || 0; S.demo = false;
  if (S.cfg.view) return connectView();
  const { host, key } = S.cfg;
  if (!host || !key) { setConn('off', 'Not connected'); go('set'); return; }
  setConn('wait', 'Connecting');
  let ws; try { ws = new WebSocket(`ws://${host.includes(':') ? host : host + ':8765'}/ws`); } catch { setConn('bad', 'Address is not valid'); return; }
  let denied = false, beat;
  const me = link = { send: (m) => { if (ws.readyState === 1) { ws.send(JSON.stringify(m)); return true; } return false; }, close: () => { clearInterval(beat); ws.close(); } };
  let seen = Date.now();
  ws.onopen = () => { ws.send(JSON.stringify({ key })); beat = setInterval(() => { me.send({ op: 'ping' }); if (Date.now() - seen > 25000) ws.close(); }, 8000); };
  ws.onmessage = (e) => { if (link !== me) return; seen = Date.now(); const m = JSON.parse(e.data); if (m.t === 'denied') { denied = true; return; } if (m.t === 'hello') { retryMs = 1000; setConn('ok', 'Live'); } on(m.t, m.d); };
  ws.onclose = () => {
    clearInterval(beat); if (link !== me) return; link = null;
    if (askedStop) { askedStop = false; tell('Stop was not confirmed', 'The connection dropped. Check the Bots page after it reconnects, or stop the bots another way.'); }
    if (denied) { setConn('bad', 'Wrong key'); go('set'); return; }
    setConn('bad', 'No connection, trying again'); banner(); retry = setTimeout(connect, retryMs); retryMs = Math.min(retryMs * 2, 15000);
  };
}
const VIEWDEMO = [['10:20', 'BEARISH', 'sell', 'Pattern', 'NIFTY: Bearish engulfing at 10:15', '5-minute candle, bearish'], ['10:52', 'LEVEL', 'wait', 'Level', 'SENSEX is at call wall 82,500', 'Price 82,478. It can turn here or break through'], ['11:12', 'BULLISH', 'buy', 'OI', 'SENSEX: OI turned bullish', 'Last 3 minutes, SENSEX at 82,130']].map(([time, label, group, bot, title, text], i) => ({ id: 'v' + i, ts: i + 1, day: '2026-01-15', time, label, group, bot, title, text, sev: 1 }));
function connectView() {
  link = { send: (m) => { if (m.op === 'candles') desk.ask(m.sym); return true; }, close: () => desk.stop() };
  Object.assign(S, { candles: {}, marks: {}, oi: null, tick: null, err: {}, plan: null }); sgFit = ''; setConn('wait', 'Connecting'); desk.start(); render(); setPage();
}
let asked = false;
function viewConn(d) {
  if (S.demo) return;
  const was = S.conn; setConn(d.c === 'login' || d.c === 'setup' ? 'bad' : d.c, d.text); S.need = d.c === 'login' || d.c === 'setup' ? d.c : '';
  if (S.need) { asked = false; go('set'); setPage(); } else if (d.c === 'ok' && (!asked || was !== 'ok')) { if (!asked && S.page === 'set') go('desk'); asked = true; askCandles(); }
  banner();
}
function demo() { disconnect(); Object.assign(S, { demo: true, alerts: [], candles: {}, err: {}, plan: null, mood: null, seen: 1, newFrom: 0 }); setConn('demo', 'Demo, made-up numbers'); link = { send: () => {}, close: () => {} }; const l = startDemo(on); link = l; askCandles(); go('desk'); }

// ── messages ──
function on(t, d) {
  if (S.cfg.view && [...(S.demo ? ['alert'] : []), 'feed', 'plan', 'pos', 'pos_err', 'bots', 'did', 'mood'].includes(t)) return;                 // the demo sends these too
  if (t === 'conn') viewConn(d);
  else if (t === 'load') { S.load = d.done < d.of ? `Loading today's ${d.sym} OI, ${Math.round(d.done / d.of * 100)}%` : ''; if (S.page === 'desk') dirPanel(); if (S.page === 'oi') oiPage(); }
  else if (t === 'hello') { S.alerts = S.cfg.view && S.demo ? VIEWDEMO : d.alerts || []; S.err = {}; askCandles(); renderAlerts(); if (S.page === 'al') { visit(); alertsPage(); } nav(); }
  else if (t === 'tick') { S.tick = d; header(); liveBar(); if (S.page === 'desk') { dirPanel(); mood(); } }
  else if (t === 'marks') { S.marks = d; if (S.cfg.view) for (const x of Object.values(d)) for (const l of Object.values(x)) l.forEach((m) => { m.bot = false; }); if (S.page === 'desk') drawChart(false); if (S.page === 'sig') sigPage(); }
  else if (t === 'mood') { S.mood = d; if (S.page === 'desk') mood(); }
  else if (t === 'plan') { S.plan = d; if (S.page === 'sig') cards(); }
  else if (t === 'oi') { S.oi = d; if (S.page === 'sig') sigPage(); if (S.page === 'oi') oiPage(); if (S.page === 'desk') { dirPanel(); levelLines(); } }
  else if (t === 'feed') { S.feed = d; if (S.page === 'bots') botsPage(); if (S.page === 'sig') sigPage(); }
  else if (t === 'pos') { S.pos = d; delete S.err.pos; nav(); if (S.page === 'pos') posPage(); if (S.page === 'sig') cards(); if (S.page === 'desk') attn(); banner(); }
  else if (t === 'pos_err') { S.err.pos = d; banner(); }
  else if (t === 'kite_err') { S.err.kite = d; banner(); }
  else if (t === 'bots') { S.bots = d; if (S.page === 'bots') botsPage(); stopBtn(); }
  else if (t === 'candles') { S.candles[d.sym] = d.rows; if (S.page === 'sig' && d.sym === S.sigsym) sigPage(); if (S.page === 'desk' && d.sym === S.sym) drawChart(true); }
  else if (t === 'alert') { S.alerts.push(d); S.alerts.sort((a, b) => (a.ts || 0) - (b.ts || 0)); S.alerts = S.alerts.slice(-300); renderAlerts(); ring(d); if (S.page === 'al' && document.hasFocus()) visit(); if (S.page === 'al') alertsPage(); nav(); }
  else if (t === 'did') { askedStop = false; tell('Done', ...d); }
  else if (t === 'op_err') { if (d.op === 'candles') { $('chartnote').textContent = 'Chart history not available: ' + d.why; } else { askedStop = false; tell('That did not work', d.why, 'Nothing was confirmed. Check the Bots page.'); } }
}
function banner() {
  const b = $('banner'), m = [];
  if (!S.demo && S.conn === 'bad' && S.tick) m.push(S.need === 'login' ? 'Log in to Kite to continue. The numbers on screen are old.' : 'No connection. The numbers on screen are old.');
  else {
    if (S.err.pos) m.push('Positions are not updating: ' + S.err.pos);
    if (S.tick && S.tick.open && !S.tick.feed) m.push('The live price feed has stopped. Prices may be up to 15 seconds old.');
  }
  b.hidden = !m.length; b.textContent = m.join('  ·  ');
}

// ── alerts ──
let audio;
function ring(a) {
  if (a.sev < 1) return;
  desk.notify({ title: (a.label ? a.label + ': ' : '') + a.title, body: a.text, sev: a.sev });
  if (S.cfg.sound === false || a.sev < 2) return;
  try {
    audio = audio || new AudioContext();
    (a.sev >= 3 ? [880, 660, 880] : [660]).forEach((f, i) => {
      const o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * 0.17;
      o.frequency.value = f; g.gain.setValueAtTime(0.13, t); g.gain.exponentialRampToValueAtTime(0.001, t + 0.15); o.connect(g).connect(audio.destination); o.start(t); o.stop(t + 0.16);
    });
  } catch { /* no sound device */ }
}
function renderAlerts() {
  fill($('alerts'), ...(S.alerts.length ? S.alerts.slice(-40).reverse().map((a) => el('div', 'item', el('time', '', a.time), el('div', '', el('b', a.sev >= 3 ? 'dn' : a.sev === 2 ? 'warn' : '', a.title), el('p', '', a.text)))) : [el('div', 'empty', 'No alerts yet today.')]));
}

function alertsPage() {
  const n = { all: 0, buy: 0, sell: 0, wait: 0, check: 0 }; for (const a of S.alerts) { n.all++; if (a.group in n) n[a.group]++; }
  seg($('alf'), (S.cfg.view ? [['all', 'All'], ['buy', 'Bullish'], ['sell', 'Bearish'], ['wait', 'Levels']] : [['all', 'All'], ['buy', 'Buy'], ['sell', 'Sell'], ['wait', 'Wait'], ['check', 'Check']]).map(([k, t]) => [k, `${t} ${n[k]}`]), S.alf, (v) => { S.alf = v; alertsPage(); });
  const box = $('allist'), y = box.scrollTop, out = [], today = S.tick ? S.tick.min.slice(0, 10) : ''; let day;
  for (const a of S.alerts.slice().reverse()) {
    if (S.alf !== 'all' && a.group !== S.alf) continue;
    if (a.day && a.day !== day) { day = a.day; out.push(el('div', 'dayh', day === today ? 'Today' : new Date(day + 'T00:00').toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' }))); }
    const r = el('div', 'al' + ((a.ts || 0) > S.newFrom ? ' new' : '') + (S.open.has(a.id) ? ' open' : ''), el('time', '', a.time), el('span', 'tag ' + (a.group || ''), (a.label || 'INFO') + (a.side && ['BUY', 'SELL', 'BLAST'].includes(a.label) ? ' ' + a.side : '')), el('div', '', el('b', '', a.title), el('p', '', a.text)), el('span', 'bot', a.bot || ''));
    r.onclick = () => { if (String(getSelection())) return; r.classList.toggle('open') ? S.open.add(a.id) : S.open.delete(a.id); }; out.push(r);
  }
  fill(box, ...(out.length ? out : [el('div', 'empty', S.alerts.length ? 'None of this kind.' : S.cfg.view ? 'No alerts yet. They appear here while the app is open in market hours.' : 'No alerts yet. New ones appear here as soon as a bot sends them.')])); box.scrollTop = y;
}

// ── header ──
function header() {
  const t = S.tick; $('clock').textContent = t.now;
  fill($('quotes'), ...[['NIFTY', 1], ['SENSEX', 1], ['BANKNIFTY', 1], ['VIX', 2]].map(([n, d]) => {
    const q = t.px[n] || {}, c = q.ltp && q.prev ? q.ltp - q.prev : null;
    return el('div', 'q', el('span', '', n === 'BANKNIFTY' ? 'BANK' : n), el('b', '', num(q.ltp, d)), c == null ? null : el('em', n === 'VIX' ? 'mut' : tone(c), sgn(c, (v) => num(v, n === 'VIX' ? 2 : 0)), el('small', '', ` ${sgn(c / q.prev * 100, (v) => v.toFixed(2))}%`)));
  }));
  banner();
}

// ── patterns ──
const MEAN = {
  'Strong bull candle': 'Buyers were in charge for the whole candle.', 'Strong bear candle': 'Sellers were in charge for the whole candle.',
  'Bullish engulfing': 'Buyers took back all of the candle before.', 'Bearish engulfing': 'Sellers took back all of the candle before.',
  'Hammer': 'Fell, then buyers pushed it back up. Possible turn up.', 'Hanging man': 'Selling showed up after a rise. Possible turn down.',
  'Shooting star': 'Rose, then sellers pushed it back down. Possible turn down.', 'Inverted hammer': 'Buyers tried to lift it after a fall. Possible turn up.',
  'Doji': 'Buyers and sellers were equal.', 'Long-legged doji': 'Big swings both ways, no winner.',
  'Dragonfly doji': 'Fell and came all the way back.', 'Gravestone doji': 'Rose and gave it all back.',
  'Morning star': 'Three candles turning from down to up.', 'Morning doji star': 'Three candles turning from down to up.',
  'Evening star': 'Three candles turning from up to down.', 'Evening doji star': 'Three candles turning from up to down.',
  'V-bottom': 'A sharp fall that turned straight back up.', 'Spike top': 'A sharp rise that turned straight back down.',
  'Double top': 'Failed twice at the same high, then broke down.', 'Double bottom': 'Held twice at the same low, then broke up.',
  'Head & shoulders': 'Three tops, the middle one highest, then broke down.', 'Inverse head & shoulders': 'Three bottoms, the middle one lowest, then broke up.' };
const mean = (n) => MEAN[n] || (n === 'Squeeze forming' ? 'Lower highs and higher lows: the range is shrinking. Watch which line it closes beyond.' : /^Squeeze/.test(n) ? 'The range shrank for over two hours, then price closed outside it.' : '') || (/[↑]/.test(n) ? 'Closed above the upper line.' : /[↓]/.test(n) ? 'Closed below the lower line.' : '');
const isDoji = (n) => /doji$/i.test(n), isStrong = (n) => /^Strong/.test(n);
const marksOf = (sym, tf) => ((S.marks[sym] || {})[tf] || []).filter((m) => S.pat === 'all' || (S.pat === 'bot' && m.bot));
const hhmm = (t) => new Date(t * 1000).toISOString().slice(11, 16);
// Candles the OI bot can trade get a yellow edge; every pattern gets a mark with its name.
function dress(bars, sym, tf) { const bot = new Set(marksOf(sym, tf).filter((m) => m.bot).map((m) => m.t)); return bars.map((b) => bot.has(b.time) ? { ...b, borderColor: '#ffd54a', wickColor: '#ffd54a' } : b); }
const SHORT = { 'Strong bull candle': 'Strong', 'Strong bear candle': 'Strong', 'Bullish engulfing': 'Engulfing', 'Bearish engulfing': 'Engulfing', 'Head & shoulders': 'H&S', 'Inverse head & shoulders': 'Inv. H&S', 'Inverted hammer': 'Inv. hammer', 'Morning doji star': 'Morning star', 'Evening doji star': 'Evening star' };
const short = (n) => SHORT[n] || n.replace(/ (breakout|breakdown)/, '').replace(/(Ascending|Descending|Symmetrical) triangle/, 'Triangle').replace(/(Rising|Falling) channel/, 'Channel');
// Names are written newest first and only where there is room at this zoom; the rest stay as dots (hover or the list has the name).
function patMarks(sym, tf, have, ch, bars) {
  const gap = (ch.timeScale().options() || {}).barSpacing || 6, idx = new Map(bars.map((b, i) => [b.time, i])), free = { up: 1e9, dn: 1e9 }, text = new Map();
  const list = marksOf(sym, tf).filter((m) => have.has(m.t)), name = (m) => m.names.filter((n) => !isDoji(n) && (m.bot || !isStrong(n)));
  for (const m of list.slice().sort((a, b) => (b.t === S.pick) - (a.t === S.pick) || !!b.sq - !!a.sq || b.t - a.t)) {
    const n = name(m); if (!n.length) continue;
    const t = short(n.find((q) => !isStrong(q)) || n[0]), side = m.side === 'bull' ? 'up' : 'dn', half = (t.length * 6.6 + 8) / 2 / gap, i = idx.get(m.t);
    if (!Array.isArray(free[side])) free[side] = [];
    if (free[side].every(([a, b]) => i + half < a || i - half > b)) { free[side].push([i - half, i + half]); text.set(m.t, t); }
  }
  return list.map((m) => {
    const up = m.side === 'bull', named = name(m);
    return { time: m.t, position: up ? 'belowBar' : 'aboveBar', shape: 'circle', size: named.length ? 0.8 : 0.4, color: m.bot ? '#ffd54a' : m.side === 'neutral' ? '#7d8896' : up ? '#35b57c' : '#e5605a', text: text.get(m.t) || '' };
  });
}
function patLines(ch, old, sym, tf, have) {
  old.forEach((l) => ch.removeSeries(l));
  const line = (o, [t1, v1, t2, v2]) => { const l = ch.addLineSeries({ lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => null, ...o }); l.setData([{ time: t1, value: v1 }, { time: t2, value: v2 }]); return l; };
  const sq = marksOf(sym, tf).filter((m) => m.sq && m.sq.every((l) => have.has(l[0]) && have.has(l[2]) && l[0] < l[2]));      // every squeeze stays drawn; dashed while it is still forming
  const all = marksOf(sym, tf).filter((m) => m.lines.length && m.lines.every((l) => have.has(l[0]) && have.has(l[2]) && l[0] < l[2])), show = all.filter((m) => m.t === S.pick);
  return [...(show.length ? show : all.slice(-1)).flatMap((m) => m.lines.map((l) => line({ color: '#5aa2e8' }, l))),
    ...sq.flatMap((m) => m.sq.map((l) => line({ color: '#e8edf2', lineWidth: 2, lineStyle: m.state === 'forming' ? 2 : 0 }, l)))];
}
function patInfo(node, sym, tf, time) {
  const list = marksOf(sym, tf), m = time ? list.find((x) => x.t === time) : list[list.length - 1];
  if (S.pat === 'off') return fill(node);
  if (!m) return fill(node, el('span', '', time ? `${hhmm(time)}: no pattern` : 'No pattern yet'));
  fill(node, el('span', '', `${time ? '' : 'Latest: '}${hhmm(m.t)} `), el('b', '', m.names.join(' + ')), el('span', '', `. ${mean(m.names[0])}${m.bot ? ' The bot trades this if OI agrees.' : ''}`));
}
const patSeg = (id) => seg($(id), [['all', S.cfg.view ? 'On' : 'All'], ...(S.cfg.view ? [] : [['bot', "Bot's"]]), ['off', 'Off']], S.pat, (v) => { S.pat = v; localStorage.pat = v; render(); });
const onZoom = (ch, f) => { let old = 0; ch.timeScale().subscribeVisibleLogicalRangeChange(() => { const g = (ch.timeScale().options() || {}).barSpacing; if (Math.abs(g - old) < 0.3) return; old = g; clearTimeout(zoomT); zoomT = setTimeout(() => f() && f()(), 120); }); };
const hover = (ch, id, at) => ch.subscribeCrosshairMove((p) => { const [s, tf] = at(); patInfo($(id), s, tf, p.time); });

// ── chart ──
const LC = LightweightCharts, theme = { layout: { background: { color: '#14191f' }, textColor: '#8d98a6', fontFamily: '"Segoe UI",sans-serif' }, grid: { vertLines: { color: '#1b2129' }, horzLines: { color: '#1b2129' } }, rightPriceScale: { borderColor: '#252c35' }, timeScale: { borderColor: '#252c35', timeVisible: true, secondsVisible: false, rightOffset: 4 }, crosshair: { mode: 0 }, autoSize: true };
let deskMarks = null, sigMarks = null, zoomT, pat1 = [], pat2 = [], chart, ser, lines = [], lineSig = '', bars = [];
function askCandles() { if (link) for (const sym of new Set(S.page === 'sig' ? [S.sigsym] : [S.sym])) link.send({ op: 'candles', sym }); }
const slot = (t, tf) => t - ((t % 86400 - 33300) % (tf * 60) + tf * 60) % (tf * 60);              // candles start at 9:15, as in Kite
function agg(rows, tf) { const out = []; for (const [t, o, h, l, c] of rows) { const k = slot(t, tf), b = out[out.length - 1]; if (b && b.time === k) { b.high = Math.max(b.high, h); b.low = Math.min(b.low, l); b.close = c; } else out.push({ time: k, open: o, high: h, low: l, close: c }); } return out; }
function drawChart(fit) {
  if (!chart) { chart = LC.createChart($('chart'), theme); hover(chart, 'info1', () => [S.sym, S.tf]); onZoom(chart, () => deskMarks); ser = chart.addCandlestickSeries({ upColor: '#35b57c', downColor: '#e5605a', wickUpColor: '#35b57c', wickDownColor: '#e5605a', borderVisible: false, priceFormat: { type: 'price', precision: 1, minMove: 0.1 } }); }
  const rows = S.candles[S.sym]; bars = rows ? agg(rows, S.tf) : []; ser.setMarkers([]); ser.setData(dress(bars, S.sym, S.tf));
  const have = new Set(bars.map((b) => b.time)); deskMarks = () => ser.setMarkers(patMarks(S.sym, S.tf, have, chart, bars)); deskMarks(); pat1 = patLines(chart, pat1, S.sym, S.tf, have); patSeg('pats1'); patInfo($('info1'), S.sym, S.tf);
  if (fit && bars.length) chart.timeScale().setVisibleLogicalRange({ from: bars.length - 95, to: bars.length + 5 });
  lineSig = ''; levelLines(); $('chartnote').textContent = rows ? '' : 'Loading chart';
}
function liveBar() {
  const t = S.tick, m = Date.parse(t.min + ':00Z') / 1000; if (!t.open) return;
  for (const s in S.candles) {
    const r = S.candles[s], v = t.px[s] && t.px[s].ltp, last = r[r.length - 1]; if (!v) continue;
    if (last && last[0] === m) { last[2] = Math.max(last[2], v); last[3] = Math.min(last[3], v); last[4] = v; } else if (!last || m > last[0]) r.push([m, v, v, v, v]);
  }
  if (S.page === 'sig' && sgs && sgFit === S.sigsym && S.candles[S.sigsym]) { const b = agg(S.candles[S.sigsym].slice(-6), 3).pop(), k = b && agg(S.candles[S.sigsym].filter((r) => r[0] >= b.time), 3)[0]; if (k) sgs.update(k); }
  const rows = S.candles[S.sym], p = t.px[S.sym] && t.px[S.sym].ltp; if (!rows || !p) return;
  if (S.page !== 'desk' || !ser) return;
  const b = agg(rows.slice(-S.tf - 1), S.tf).pop(), k = slot(m, S.tf), all = agg(rows.filter((r) => r[0] >= k), S.tf)[0] || b; ser.update(all); levelLines();
}
function levelLines() {
  if (!ser) return;
  const lv = (S.oi && S.oi.levels[S.sym]) || [], p = S.tick && S.tick.px[S.sym] ? S.tick.px[S.sym].ltp : 0;
  const pick = [...lv.filter((x) => x[0] <= p).sort((a, b) => b[0] - a[0]).slice(0, 2), ...lv.filter((x) => x[0] > p).sort((a, b) => a[0] - b[0]).slice(0, 2)];
  const all = S.candles[S.sym] || [], d = all.length && Math.floor(all[all.length - 1][0] / 86400), today = all.filter((r) => Math.floor(r[0] / 86400) === d);
  const ends = today.length ? [[Math.max(...today.map((r) => r[2])), 'Day high'], [Math.min(...today.map((r) => r[3])), 'Day low']] : [];
  const sig = S.sym + JSON.stringify([pick, ends]); if (sig === lineSig) return; lineSig = sig;
  lines.forEach((l) => ser.removePriceLine(l)); lines = pick.map(([v, n]) => ser.createPriceLine({ price: v, color: v > p ? '#a65b57' : '#3f8a68', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: n }));
  for (const [price, title] of ends) lines.push(ser.createPriceLine({ price, title, color: '#b9c2cd', lineWidth: 1, lineStyle: 0, axisLabelVisible: true }));
}

// ── live desk panels ──
function attn() {
  if (S.cfg.view) return;
  const n = $('attn'), d = S.pos; if (!d) { fill(n, el('h2', '', 'My positions'), el('div', 'empty', S.err.pos ? 'Not available: ' + S.err.pos : 'Waiting for Kite.')); return; }
  const open = d.rows.filter((r) => r.qty);
  fill(n, el('h2', '', 'My positions'), ...(open.length ? open.slice(0, 4).map((r) => el('div', 'attn-row', el('div', '', el('b', '', r.ts), el('span', 'n ' + tone(r.pnl), sgn(r.pnl, (v) => '₹' + num(v)))),
    el('div', r.warn.length ? (r.warn.some((w) => w[1] >= 3) ? 'dn' : 'warn') : 'mut', r.warn.length ? r.warn.map((w) => w[2]).join(', ') : `stop at ₹${num(r.stop, 1)}`))) : [el('div', 'empty', 'No open positions.')]));
}
// How big the next hour may be, never which way. A reading older than 20 minutes is not shown.
const MOODS = ['Calm', 'Quiet', 'Normal', 'Lively', 'Wild'];
function mood() {
  if (S.cfg.view) return;
  const n = $('mood'), m = S.mood, now = S.tick ? S.tick.min : '', mins = (x) => +x.slice(0, 2) * 60 + +x.slice(3, 5);
  const age = m && now.slice(0, 10) === m.day ? mins(now.slice(11)) - mins(m.at) : -1, sig = m && age >= 0 && age <= 20 ? JSON.stringify(m) : 'none';
  if (n.dataset.sig === sig) return; n.dataset.sig = sig;
  const row = (a, b) => el('div', 'moodrow', el('span', '', a), el('b', '', b)), head = el('h2', '', 'Market mood: NIFTY, next hour');
  if (sig === 'none') { fill(n, head, el('div', 'empty', 'No reading now. It updates every 15 minutes, 9:45 to 14:45.')); return; }
  fill(n, head, el('div', 'moodtop', el('b', '', MOODS[m.grade]), el('span', 'note', 'from ' + m.at)), el('div', 'scale', ...MOODS.map((x, i) => el('span', i === m.grade ? 'on' : '', x))),
    row('Likely biggest move', `about ${num(m.pts)} points`), row(`Chance of ${num(m.big)}+ points`, m.chance + '%'), el('p', 'sidenote', 'Up or down is not predicted. Does not affect orders.'));
}
function delta(rows, win) {
  const a = rows[rows.length - 1]; if (!a) return null; const m = (r) => +r[0].slice(0, 2) * 60 + +r[0].slice(3); let b;
  for (let i = rows.length - 2; i >= 0; i--) if (m(a) - m(rows[i]) >= win && rows[i][9] === a[9] && rows[i][10] === a[10]) { b = rows[i]; break; }
  if (!b || m(a) - m(b) > win + 2) return null;
  const bear = a[2] - b[2], bull = a[3] - b[3], need = (a[7] + a[8]) * 0.005 * win / 15;                   // the OI bot's own rule
  return { bull, bear, say: bull - bear >= need && (bear <= 0 || bull >= 2 * bear) ? 'Bullish' : bear - bull >= need && (bull <= 0 || bear >= 2 * bull) ? 'Bearish' : 'Not clear' };
}
const sayTone = (s) => /^bull/i.test(s) ? 'up' : /^bear/i.test(s) ? 'dn' : 'mut';
const cap = (s) => s ? s[0] + s.slice(1).toLowerCase() : '–';
function dirPanel() {
  const n = $('oidir'), o = S.oi; if (!o) { fill(n, el('h2', '', 'OI direction'), el('div', 'empty', S.cfg.view ? S.load || 'Waiting for Kite.' : 'Waiting for the OI bot.')); return; }
  const g = el('div', 'dir', el('span'), el('span', '', 'NIFTY'), el('span', '', 'SENSEX'));
  const row = (name, f) => { g.append(el('span', '', name), ...['NIFTY', 'SENSEX'].map((s) => { const v = f(s, o.rows[s] || []); return el('b', sayTone(v), v); })); };
  row('3 min', (s, r) => (delta(r, 3) || { say: '–' }).say); row('15 min', (s, r) => (delta(r, 15) || { say: '–' }).say); row('Day', (s) => cap((o.bias[s] || {}).bias)); row('Walls', (s) => o.walls[s] ? `${num(o.walls[s][1])} – ${num(o.walls[s][0])}` : '–');
  fill(n, el('h2', '', o.today ? 'OI direction' : `OI direction, last market day (${o.day})`), g);
}

// ── OI + Chart ──
let sgc, sgs, sgh, sgLines = [], sgFit = '';
const MARK = { true: ['up', '✓'], false: ['dn', '✕'], null: ['mut', '…'] };
function cards() {
  if (S.cfg.view) { fill($('cards'), ...['SENSEX', 'NIFTY'].map((s) => { const d = delta((S.oi && S.oi.rows[s]) || [], 3), c = el('button', 'card' + (s === S.sigsym ? ' on' : ''), el('div', 'top', el('span', '', s), el('span', 'n', S.tick && S.tick.px[s] ? num(S.tick.px[s].ltp, 1) : '–')), el('h1', d ? sayTone(d.say) : 'mut', d ? `OI: ${d.say.toLowerCase()}` : 'OI: –'), el('p', '', d ? `Last 3 minutes: bullish ${lakh(d.bull)}, bearish ${lakh(d.bear)}` : S.load || 'Needs a few minutes of data')); c.dataset.sym = s; c.onclick = () => { S.sigsym = s; sigPage(); if (!S.candles[s]) askCandles(); }; return c; })); return; }
  const p = S.plan || {};
  fill($('cards'), ...['SENSEX', 'NIFTY'].map((s) => {
    const x = p[s], px = S.tick && S.tick.px[s] ? num(S.tick.px[s].ltp, 1) : '–', c = el('button', 'card' + (s === S.sigsym ? ' on' : ''), el('div', 'top', el('span', '', s), el('span', 'n', px)));
    c.dataset.sym = s; c.onclick = () => { S.sigsym = s; sigPage(); if (!S.candles[s]) askCandles(); };
    if (!x) { c.append(el('h1', 'mut', p.err ? 'Not available' : 'Waiting for the droplet'), el('p', '', p.err || (S.conn === 'ok' ? 'If this stays, the droplet needs the newer server.' : ''))); return c; }
    c.append(el('h1', x.state === 'CE' ? 'up' : x.state === 'PE' ? 'dn' : x.state === 'closed' ? 'mut' : '', x.head), el('p', '', x.text));
    x.steps.forEach((k, i) => c.append(el('div', 'step', el('span', MARK[k.ok][0], MARK[k.ok][1]), el('span', '', ['Candle', 'OI', 'Room'][i]), el('span', '', k.text))));
    for (const r of S.pos ? S.pos.rows.filter((q) => q.qty && q.ts.startsWith(s)) : []) c.append(el('div', 'hold', el('span', '', `You hold ${r.ts}, ${r.stop ? `stop ₹${num(r.stop, 1)}` : 'no stop'}`), el('b', tone(r.pnl), sgn(r.pnl, (v) => '₹' + num(v)))));
    return c;
  }));
}
function sigPage() {
  cards(); const s = S.sigsym, o = S.oi, rows = S.candles[s], bars3 = rows ? agg(rows, 3) : [];
  $('sighead').textContent = rows ? `${s}, 3 min` : `${s}, loading`;
  if (!sgc) {
    sgc = LC.createChart($('sigchart'), theme); hover(sgc, 'info2', () => [S.sigsym, 3]); onZoom(sgc, () => sigMarks);
    sgs = sgc.addCandlestickSeries({ upColor: '#35b57c', downColor: '#e5605a', wickUpColor: '#35b57c', wickDownColor: '#e5605a', borderVisible: false, priceFormat: { type: 'price', precision: 1, minMove: 0.1 } });
    sgs.priceScale().applyOptions({ scaleMargins: { top: 0.08, bottom: 0.3 } });
    sgh = sgc.addHistogramSeries({ priceScaleId: 'oi', priceLineVisible: false, lastValueVisible: false }); sgh.priceScale().applyOptions({ scaleMargins: { top: 0.76, bottom: 0 } });
  }
  sgLines.forEach((l) => sgs.removePriceLine(l)); sgLines = []; sgs.setMarkers([]);                    // arrows go first: they need the candles under them
  if (sgFit !== s) { sgh.setData([]); sgs.setData([]); }
  if (bars3.length) sgs.setData(dress(bars3, s, 3));
  patSeg('pats2'); patInfo($('info2'), s, 3);
  const w = o && o.walls[s]; if (w && bars3.length) sgLines = [[w[0], '#a65b57', 'Call wall'], [w[1], '#3f8a68', 'Put wall']].map(([price, color, title]) => sgs.createPriceLine({ price, color, title, lineWidth: 1, lineStyle: 2, axisLabelVisible: true }));
  const at = (hm) => { const t = Date.parse(`${o.day}T${hm}:00Z`) / 1000; return t - t % 180; }, h = {}, or = (o && o.rows[s]) || [];
  for (let i = 1; i < or.length; i++) { const a = or[i], b = or[i - 1]; if (a[9] === b[9] && a[10] === b[10]) h[at(a[0])] = (h[at(a[0])] || 0) + (a[3] - b[3]) - (a[2] - b[2]); }
  if (bars3.length) sgh.setData(Object.keys(h).map(Number).filter((t) => t >= bars3[0].time).sort((a, b) => a - b).map((time) => ({ time, value: h[time], color: h[time] >= 0 ? '#35b57c99' : '#e5605a99' })));
  const mine = S.feed.filter((f) => f.sym === s), have = new Set(bars3.map((b) => b.time));
  pat2 = patLines(sgc, pat2, s, 3, have);
  sigMarks = () => bars3.length && sgs.setMarkers([...patMarks(s, 3, have, sgc, bars3), ...(!o ? [] : mine.filter((f) => f.kind === 'signal' && have.has(at(f.time))).map((f) => ({ time: at(f.time), position: f.side === 'CE' ? 'belowBar' : 'aboveBar', shape: f.side === 'CE' ? 'arrowUp' : 'arrowDown', size: 1.6, color: f.side === 'CE' ? '#35b57c' : '#e5605a', text: f.side + (/✓ BUY/.test(f.status) ? ' bought' : ' signal') })))].sort((a, b) => a.time - b.time)); sigMarks();
  if (bars3.length && sgFit !== s) { sgFit = s; sgc.timeScale().setVisibleLogicalRange({ from: bars3.length - 80, to: bars3.length + 4 }); }
  if (S.cfg.view) S.side = 'pat'; else seg($('sidetab'), [['pat', 'Patterns'], ['bot', 'What the bot did']], S.side, (v) => { S.side = v; sigPage(); });
  $('sidenote').textContent = S.side === 'pat' ? 'A pattern alone was right only about half the time in an 81-day test.' + (S.cfg.view ? ' This is not advice.' : ' Yellow ones are traded only if OI agrees.') : `${s}${o && !o.today ? `, ${o.day}` : ', today'}`;
  if (S.side === 'pat') {
    const list = ((S.marks[s] || {})[3] || []).filter((m) => S.pat !== 'bot' || m.bot), last = list.length ? Math.floor(list[list.length - 1].t / 86400) : 0;
    fill($('sigfeed'), ...(list.length ? list.filter((m) => Math.floor(m.t / 86400) === last && !m.names.every(isDoji)).reverse().map((m) => {
      const hit = o && Date.parse(o.day + 'T00:00:00Z') / 86400000 === last ? mine.find((f) => { const d = Date.parse(`${o.day}T${f.time}:00Z`) / 1000 - m.t; return d > 0 && d <= 240; }) : null;
      const r = el('div', 'item pick', el('time', '', hhmm(m.t)), el('div', '', el('b', m.side === 'bull' ? 'up' : m.side === 'bear' ? 'dn' : '', m.names.join(' + ')), el('p', '', m.note || mean(m.names[0])),
        m.bot ? el('p', 'uses', hit ? (hit.kind === 'signal' ? `Bot signalled ${hit.side}. ${hit.status}` : `Bot stayed out: ${hit.text}`) : `Right size (${m.size}×), but OI did not agree or the bot was paused`) : null));
      r.onclick = () => { S.pick = m.t; sigPage(); const i = bars3.findIndex((b) => b.time === m.t); if (i >= 0) sgc.timeScale().setVisibleLogicalRange({ from: i - 50, to: i + 25 }); }; return r;
    }) : [el('div', 'empty', 'No patterns yet.')]));
    return;
  }
  fill($('sigfeed'), ...(mine.length ? mine.slice().reverse().map((f) => el('div', 'item', el('time', '', f.time), el('div', '', el('b', f.kind === 'skip' ? 'mut' : f.side === 'CE' ? 'up' : 'dn', f.kind === 'signal' ? 'Signal ' + f.title : f.title), el('p', '', f.text), f.status ? el('p', /✓/.test(f.status) ? 'up' : 'warn', f.status) : null))) : [el('div', 'empty', 'Nothing yet.')]));
}

// ── positions ──
const table = (heads, rows) => { const t = el('table', '', el('thead', '', el('tr', '', ...heads.map(([h, c]) => el('th', c || '', h))))); t.append(el('tbody', '', ...rows)); return t; };
const stat = (name, val, cls, sub) => el('div', 'stat', el('span', '', name), el('b', cls || '', val), sub ? el('small', '', sub) : null);
function posPage() {
  const p = $('p-pos'), d = S.pos, y = p.scrollTop; if (!d) { fill(p, el('h1', '', 'Positions'), el('div', 'empty', S.err.pos ? 'Not available: ' + S.err.pos : 'Waiting for Kite.')); return; }
  const open = d.rows.filter((r) => r.qty), nos = open.filter((r) => r.warn.some((w) => w[0] === 'no_stop')).length;
  fill(p, el('div', 'head', el('h1', '', 'Positions'), el('span', 'note', 'Updated ' + d.at)),
    el('div', 'stats', stat('Profit or loss', sgn(d.pnl, (v) => '₹' + num(v)), tone(d.pnl), 'before charges'), stat('Free funds', rs(d.funds)), stat('Without a stop', String(nos), nos ? 'dn' : ''), stat('Rejected orders today', String(d.n_rejected), d.n_rejected ? 'warn' : '')),
    el('div', 'panel', table([['Position'], ['Qty', 'n'], ['Buy price', 'n'], ['Now', 'n'], ['Profit or loss', 'n'], ['Stop', 'n'], ['Needs attention']], d.rows.length ? d.rows.map((r) => el('tr', r.qty ? '' : 'closed',
      el('td', '', el('b', '', r.ts), el('div', 'mut', r.qty ? `${r.product}${r.days != null ? ` · ${r.days <= 0 ? 'expires today' : r.days === 1 ? '1 day left' : r.days + ' days left'}` : ''}` : 'closed')), el('td', 'n', num(r.qty)), el('td', 'n', r.avg ? num(r.avg, 2) : '–'), el('td', 'n', num(r.ltp, 2)), el('td', 'n ' + tone(r.pnl), sgn(r.pnl, (v) => num(v))), el('td', 'n', r.stop ? num(r.stop, 2) : '–'),
      el('td', '', ...(r.warn.map((w) => el('div', w[1] >= 3 ? 'dn' : 'warn', cap1(w[2]))))))) : [el('tr', '', el('td', 'empty', 'No positions today.'))])),
    d.rejected.length ? el('div', 'panel', el('h2', '', 'Rejected orders'), table([['Last'], ['Order'], ['Times', 'n'], ['Reason from Zerodha']], d.rejected.map((g) => el('tr', '', el('td', '', g.last), el('td', '', `${g.side} ${g.ts}`), el('td', 'n ' + (g.n >= 3 ? 'dn' : ''), String(g.n)), el('td', 'mut', g.why || 'no reason given'))))) : null,
    el('div', 'panel', el('h2', '', 'Orders today'), d.orders.length ? table([['Time'], ['Order'], ['Qty', 'n'], ['Price', 'n'], ['Status'], ['Placed by']], d.orders.map((o) => el('tr', '', el('td', '', o.time), el('td', '', el('span', o.side === 'BUY' ? 'up' : 'dn', o.side), ' ' + o.ts), el('td', 'n', num(o.qty)), el('td', 'n', num(o.price, 2)), el('td', '', cap(o.status)), el('td', 'mut', { oitrend: 'OI bot', niftypulse: 'NIFTY Pulse', oimon: 'OI monitor' }[o.tag] || (o.tag || 'You'))))) : el('div', 'empty', 'No orders today.')));
  p.scrollTop = y;
}
const cap1 = (s) => s[0].toUpperCase() + s.slice(1);

// ── OI page ──
let oic, bull, bear, spc, spl;
function oiPage() {
  const o = S.oi, s = S.oisym; seg($('oisyms'), [['SENSEX', 'SENSEX'], ['NIFTY', 'NIFTY']], s, (v) => { S.oisym = v; oiPage(); }); if (!o) { $('oinote').textContent = S.cfg.view ? S.load || 'Waiting for Kite' : 'Waiting for the OI bot'; return; }
  const rows = o.rows[s] || [], a = rows[rows.length - 1], d3 = delta(rows, 3), d15 = delta(rows, 15), w = o.walls[s], b = o.bias[s];
  $('oinote').textContent = a ? `${o.today ? 'Last scan' : o.day + ', last scan'} ${a[0]}` : 'No scans yet today';
  const sub = (d) => d ? `bullish ${lakh(d.bull)}, bearish ${lakh(d.bear)}` : 'needs more scans', say = (d) => d ? d.say : '–';
  fill($('oistats'), stat('Last 3 minutes', say(d3), sayTone(say(d3)), sub(d3)), stat('Last 15 minutes', say(d15), sayTone(say(d15)), sub(d15)), stat('Whole day', cap(b && b.bias), sayTone(b && b.bias || ''), b ? `difference ${b.diff > 0 ? '+' : ''}${b.diff}%` : ''),
    stat('Call wall above', w ? num(w[0]) : '–', '', w && a ? `${num(w[0] - a[1])} points away` : ''), stat('Put wall below', w ? num(w[1]) : '–', '', w && a ? `${num(a[1] - w[1])} points away` : ''));
  if (!oic) {
    const L = (c, color, dec) => c.addLineSeries({ color, lineWidth: 2, priceLineVisible: false, priceFormat: { type: 'price', precision: dec, minMove: 10 ** -dec } });
    oic = LC.createChart($('oichart'), theme); bull = L(oic, '#35b57c', 2); bear = L(oic, '#e5605a', 2); spc = LC.createChart($('spotchart'), theme); spl = L(spc, '#5aa2e8', 1);
    let lock = false; const tie = (x, y) => x.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (r && !lock) { lock = true; y.timeScale().setVisibleLogicalRange(r); lock = false; } }); tie(oic, spc); tie(spc, oic);
  }
  $('spothead').textContent = s; const ser2 = (i, k) => rows.map((r) => ({ time: Date.parse(`${o.day}T${r[0]}:00Z`) / 1000, value: r[i] / k }));
  const first = oiPage.sym !== s + o.day; oiPage.sym = s + o.day; bull.setData(ser2(3, 1e5)); bear.setData(ser2(2, 1e5)); spl.setData(ser2(1, 1)); if (first) { oic.timeScale().fitContent(); spc.timeScale().fitContent(); }
}

// ── bots ──
const STATE = { ok: ['up', 'Running'], idle: ['mut', 'Waiting'], late: ['dn', 'May have stopped'], missing: ['dn', 'Not found'] }, ORD = { on: 'Real orders on', stopped: 'New buys stopped', off: 'Off', none: 'Alerts only' };
function botsPage() {
  const p = $('p-bots'), y = p.scrollTop, oi = S.bots.find((b) => b.id === 'oi'), act = oi && oi.orders === 'stopped' ? el('button', '', 'Allow new buys again') : null; if (act) act.onclick = askResume;
  fill(p, el('div', 'head', el('h1', '', 'Bots'), act),
    el('div', 'panel', S.bots.length ? table([['Bot'], ['State'], ['Last activity', 'n'], ['Orders']], S.bots.map((b) => el('tr', '', el('td', '', el('b', '', b.name), el('div', 'mut', b.what)), el('td', STATE[b.state][0], STATE[b.state][1]), el('td', 'n', b.age == null ? '–' : b.age < 1.5 ? 'just now' : b.age < 120 ? `${num(b.age)} min ago` : `${num(b.age / 60)} h ago`), el('td', '', el('span', 'pill ' + b.orders, ORD[b.orders]))))) : el('div', 'empty', 'Waiting for the droplet.')),
    el('div', 'panel', el('h2', '', `What the OI bot decided${S.oi && !S.oi.today ? ` on ${S.oi.day}` : ' today'}`), S.feed.length ? table([['Time'], ['Decision'], ['Why']], S.feed.slice().reverse().map((f) => el('tr', f.kind === 'skip' ? 'closed' : '', el('td', '', f.time), el('td', '', el('b', '', f.title), f.prem ? el('div', 'mut', `at ₹${num(f.prem, 2)}`) : null), el('td', '', f.text, f.status ? el('div', /✓/.test(f.status) ? 'up' : 'warn', f.status) : null)))) : el('div', 'empty', 'No signals yet.')));
  p.scrollTop = y;
}
function stopBtn() { const on = S.bots.filter((b) => b.orders === 'on').length, b = $('stop'); b.disabled = !!S.bots.length && !on; b.textContent = S.bots.length && !on ? 'No bot is buying' : 'Stop all buying'; }

// ── dialogs ──
function dialog(title, body, acts) { const d = $('dlg'); fill(d, el('h1', '', title), ...body.map((t) => el('p', '', t)), el('div', 'acts', ...acts.map(([t, cls, fn]) => { const b = el('button', cls, t); b.onclick = () => { d.close(); if (fn) fn(); }; return b; }))); if (!d.open) d.showModal(); }
function tell(title, ...body) { dialog(title, body, [['Close', '']]); }
function askStop() {
  dialog('Stop all buying?', ['The OI bot stops buying at once. It keeps watching and selling what it already holds.', 'Chart bot and NIFTY Pulse only read this when they next start. The result will list what changed for each bot.', 'Your own trades are not touched.'],
    [['Keep running', ''], ['Stop all buying', 'danger', () => { askedStop = true; if (!link || link.send({ op: 'stop_all' }) === false) { askedStop = false; tell('Not sent', 'There is no connection to the droplet, so the bots are still running.'); } }]]);
}
function askResume() { dialog('Allow new buys again?', ['The OI bot will place real buy orders from its next signal.'], [['Keep stopped', ''], ['Allow new buys', 'danger', () => link && link.send({ op: 'resume_oi', confirm: 'RESUME' })]]); }

// ── settings ──
function viewSet(p) {
  const key = el('input'), sec = el('input'), f = el('form'), save = el('button', '', 'Save'), log = el('button', 'main', 'Log in to Kite'), dm = el('button', '', 'Try the demo'), snd = el('input'), auto = el('input'); key.type = 'text'; sec.type = 'password'; key.id = 'key'; sec.id = 'secret'; log.id = 'login'; dm.id = 'demo'; log.type = dm.type = 'button'; snd.type = auto.type = 'checkbox'; key.spellcheck = false;
  key.value = S.cfg.key || ''; sec.placeholder = S.cfg.hasSecret ? 'Saved' : ''; snd.checked = S.cfg.sound !== false; snd.onchange = () => { S.cfg.sound = snd.checked; desk.setCfg({ sound: snd.checked }).catch(() => {}); }; auto.checked = !!S.cfg.autostart; auto.onchange = () => desk.autostart(auto.checked);
  const store = async () => { try { await desk.setCfg({ key: key.value, secret: sec.value }); S.cfg = await desk.getCfg(); sec.value = ''; sec.placeholder = S.cfg.hasSecret ? 'Saved' : ''; if (!S.cfg.key || !S.cfg.hasSecret) { tell('Not complete', 'Enter both the API key and the API secret.'); return false; } return true; } catch (x) { tell('Not saved', String(x.message || x)); return false; } };
  f.onsubmit = async (e) => { e.preventDefault(); if (await store()) connect(); };
  log.onclick = async () => { if (await store()) { S.demo = false; desk.login().catch((x) => tell('Kite login did not open', String(x.message || x))); } }; dm.onclick = demo;
  f.append(el('label', '', el('span', '', 'Kite API key'), key), el('label', '', el('span', '', 'Kite API secret'), sec), el('div', 'bar', log, save, dm));
  fill(p, el('h1', '', 'Settings'), el('div', 'panel', el('h2', '', 'Your Kite connection'), f, el('p', 'mut', 'You need your own Kite Connect app with the paid data plan. Its key and secret are on developers.kite.trade. Log in once every morning: Zerodha ends each login overnight.'), el('p', 'mut', 'This app can only read prices, charts and OI. It cannot place, change or cancel an order. Your key is stored on this computer and is sent only to Zerodha.')),
    el('div', 'panel', el('h2', '', 'This computer'), el('label', 'chk', snd, el('div', '', 'Play a sound for alerts')), el('label', 'chk', auto, el('div', '', 'Start with Windows')), el('p', 'mut', 'Closing the window keeps the app running next to the clock, so alerts still arrive. Right-click its icon there to quit.')), el('div', 'mut', 'Version ' + (S.cfg.version || '')));
}
function setPage() {
  const p = $('p-set'); if (p.childElementCount) return; if (S.cfg.view) return viewSet(p);
  const host = el('input'), key = el('input'), snd = el('input'), auto = el('input'), f = el('form'), save = el('button', '', 'Save and connect'), dm = el('button', '', 'Try the demo'); host.type = 'text'; key.type = 'password'; snd.type = auto.type = 'checkbox'; host.id = 'host'; key.id = 'key'; dm.type = 'button'; dm.id = 'demo';
  host.value = S.cfg.host || ''; key.value = S.cfg.key || ''; snd.checked = S.cfg.sound !== false; auto.checked = !!S.cfg.autostart; host.placeholder = '127.0.0.1'; host.spellcheck = false;
  f.append(el('label', '', el('span', '', 'Droplet address (127.0.0.1 with an SSH link)'), host), el('label', '', el('span', '', 'Terminal key'), key), el('div', 'bar', save, dm));
  f.onsubmit = async (e) => { e.preventDefault(); const h = host.value.trim(); if (!/^[A-Za-z0-9.-]+(:\d+)?$/.test(h)) { tell('Check the address', 'It should look like 127.0.0.1.'); return; } Object.assign(S.cfg, { host: h, key: key.value.trim() }); try { await desk.setCfg(S.cfg); } catch (x) { tell('The key was not saved', String(x.message || x)); } retryMs = 1000; connect(); if (link) go('desk'); };
  dm.onclick = demo; snd.onchange = () => { S.cfg.sound = snd.checked; desk.setCfg(S.cfg).catch(() => {}); }; auto.onchange = () => desk.autostart(auto.checked);
  fill(p, el('h1', '', 'Settings'), el('div', 'panel', el('h2', '', 'Connection'), f), el('div', 'panel', el('h2', '', 'This computer'), el('label', 'chk', snd, el('div', '', 'Play a sound for important alerts')), el('label', 'chk', auto, el('div', '', 'Start with Windows')), el('p', 'mut', 'Closing the window keeps the app running next to the clock, so alerts still arrive. Right-click its icon there to quit.')), el('div', 'mut', 'Version ' + (S.cfg.version || '')));
}

function render() {
  const p = S.page; if (p === 'desk') { seg($('syms'), [['SENSEX', 'SENSEX'], ['NIFTY', 'NIFTY'], ['BANKNIFTY', 'BANK']], S.sym, (v) => { S.sym = v; render(); if (!S.candles[v]) askCandles(); }); seg($('tfs'), [1, 3, 5, ...(S.cfg.view ? [] : [10]), 15].map((t) => [t, t + 'm']), S.tf, (v) => { S.tf = v; render(); }); drawChart(true); attn(); mood(); dirPanel(); renderAlerts(); }
  if (p === 'al') alertsPage();
  if (p === 'sig') { sigPage(); if (!S.candles[S.sigsym]) askCandles(); }
  if (p === 'pos') posPage(); if (p === 'oi') oiPage(); if (p === 'bots') botsPage(); if (p === 'set') setPage(); stopBtn();
}
$('stop').onclick = askStop;
window.addEventListener('focus', () => { if (S.page === 'al') { visit(); nav(); } });
setInterval(() => { if (S.conn === 'ok' && S.tick && S.tick.open) askCandles2(); }, 120000);
function askCandles2() { if (S.page === 'sig') return askCandles(); const keep = chart && chart.timeScale().getVisibleLogicalRange(); askCandles(); if (keep) setTimeout(() => chart.timeScale().setVisibleLogicalRange(keep), 1500); }
desk.getCfg().then((c) => { S.cfg = c; document.body.classList.toggle('view', !!c.view); if (c.view) { S.pat = S.pat === 'bot' ? 'all' : S.pat; desk.onFeed(on); } go('desk'); if (c.demo) demo(); else connect(); });
