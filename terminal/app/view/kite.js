// Read-only Kite client. Only the addresses in READ can be asked for, so this app has no way to place, change or cancel an order.
'use strict';
const crypto = require('crypto');
const READ = [/^\/quote$/, /^\/quote\/ohlc$/, /^\/instruments\/(NFO|BFO)$/, /^\/instruments\/historical\/\d+\/(minute|5minute|day)$/];
const GAP = { quote: 1100, historical: 400, other: 200 };       // Kite allows 1 quote call and 3 history calls a second
class Kite {
  constructor(base = 'https://api.kite.trade', gap = GAP) { this.base = base; this.gap = gap; this.free = {}; this.key = this.token = ''; }
  async slot(kind) { const now = Date.now(), at = Math.max(now, this.free[kind] || 0); this.free[kind] = at + this.gap[kind]; if (at > now) await new Promise((r) => setTimeout(r, at - now)); }
  async get(path, params, raw) {
    if (!READ.some((r) => r.test(path))) throw new Error('not allowed: ' + path);
    const kind = path.startsWith('/quote') ? 'quote' : path.includes('historical') ? 'historical' : 'other', q = params ? '?' + new URLSearchParams(params) : '';
    for (let n = 0; ; n++) {
      await this.slot(kind);
      const r = await fetch(this.base + path + q, { headers: { 'X-Kite-Version': '3', Authorization: `token ${this.key}:${this.token}` }, signal: AbortSignal.timeout(raw ? 60000 : 10000) });
      if (r.status === 429 && n < 3) { await new Promise((z) => setTimeout(z, 1500 * (n + 1))); continue; }
      if (r.ok && raw) return r.text();
      const j = await r.json().catch(() => ({}));
      if (r.ok) return j.data;
      const e = new Error(j.message || 'Kite answered ' + r.status); e.login = r.status === 403 && j.error_type !== 'PermissionException'; throw e;
    }
  }
  loginUrl(key) { return 'https://kite.zerodha.com/connect/login?v=3&api_key=' + encodeURIComponent(key); }
  async session(key, secret, request) {
    const r = await fetch(this.base + '/session/token', { method: 'POST', headers: { 'X-Kite-Version': '3' }, signal: AbortSignal.timeout(15000),
      body: new URLSearchParams({ api_key: key, request_token: request, checksum: crypto.createHash('sha256').update(key + request + secret).digest('hex') }) });
    const j = await r.json().catch(() => ({})); if (!r.ok || !j.data) throw new Error(j.message || 'Kite answered ' + r.status);
    return j.data.access_token;
  }
}
module.exports = { Kite };
