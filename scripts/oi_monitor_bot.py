"""
OI monitor — all F&O stocks, every 10 minutes, ntfy push for NEW strong CE / PE signals.
Orders: with OI_AUTO_TRADE=1 in .env each NEW signal also BUYs the ATM CE / PE of the
current monthly expiry — OI_LOTS lots (default 1), LIMIT just above the ask, tag "oimon",
at most OI_MAX_ORDERS (default 5) a day, none after 15:00; unfilled after 8 s → cancelled.
  OI_PRODUCT=NRML (default): carried overnight. No stop / target is placed — set them in
      Kite by hand. OI_GTT=1 adds an OCO GTT on each fill instead: stop OI_SL_PCT (20) %
      below the fill, target OI_TARGET_PCT (40) % above.
      No order within 4 days of expiry (stock options are physically settled) — unless OI_ROLL_DAYS is set:
      OI_ROLL_DAYS=4 buys NEXT month's ATM CE / PE when this month's expiry is under 4 days away (signals
      still come from this month's OI; the bot quotes the next-month contract for its exits).
  OI_PRODUCT=MIS: intraday, no GTT; Zerodha squares it off ~15:20.
The result (filled + GTT / Kite's rejection reason) is added to the push.

Trigger (OI_TRIGGER): start (default) = buy when a move BEGINS — screener/oi_start.py: a breakout of
  the last hour's range in the last ~10 min, still early (≤ 0.6 % beyond, ≤ 1 % from VWAP), near-ATM OI
  flipping the same way in those 10 min, volume ≥ 1.5× normal, yesterday's OI not against, NIFTY not
  against; ordered at once, no new orders from OI_LAST_ORDER (14:30). Run every 5 minutes.
  Exits of start trades (screener/oi_exit.py, OI_EXIT=1): take profit when the move turns (2 of: OI
  writers building again on the trade's side, stock gave back ≥ 35 % of its move, stock turned in 10 min;
  premium ≥ +5 %), lock half of a +20 % gain, stop when the stock is back past the broken level or the
  premium is −25 %, square-off at OI_EXIT_BY (15:15). Alerts-only mode follows them as paper trades.
  5-EMA alert candle (screener/alert_candle.py): OI_NO_CHASE=1 skips a start whose last 5-min candle is
  already entirely beyond the 5 EMA in its direction or RSI > 70 / < 30; OI_ALERT_EXIT=profit exits once in
  profit when an opposite alert candle (entirely beyond the 5 EMA against the move) is broken
  (any = also at a loss, 0 = off).
  OI_ORDER_FROM=1000: starts before 10:00 are pushed as alerts only, orders from 10:00 (not set = from 09:35).
  OI_AGAINST_WRITE=1.5: day type from NIFTY each scan (screener/oi_rules.day_type: UP = ≥ 0.25 % above yesterday's
  close and above today's open, DOWN = the mirror, else FLAT — a fading gap is FLAT). A trade WITH the day needs
  nothing more; a trade AGAINST it, or any trade on a FLAT day, needs the writers on the other side building in
  the same 10 min (PE: near-ATM calls added ≥ 1.5 % = a ceiling; CE: puts added ≥ 1.5 % = a floor) — covering
  alone is not enough. Replaces the NIFTY ±0.5 % block. 0 / not set = the old block.
  Entry / exit refinements (screener/oi_entry.py, screener/oi_exit.py — all off unless set):
  OI_ENTRY=retest      a START is ARMED, not bought; bought on a later scan when the stock pulls back to within
                       0.15 % of the broken level (still beyond it) and the writers build a new floor there (CE: puts
                       at the strike at / below the level up ≥ 1 % in 10 min). Cancelled if the stock goes back past
                       the level, after OI_RETEST_MIN (45) min, or from OI_RETEST_UNTIL (1300).
  OI_EXHAUST=1         no buy when the crossed wall is already covered ≥ 40 % from today's peak and flat, or the
                       next wall is within 0.5 %.
  OI_PREMIUM_CHECK=1   no buy when the ATM premium jumped ≥ 10 % in 10 min, more than 2× what the stock explains.
  OI_SL_ORDER=15       right after a fill a real SL order sits in Kite 15 % below the entry (and the bot exits at
                       −15 % itself if that order is missing); the bot cancels it before its own exits.
  OI_TP_MIN=15 · OI_TP_NEED_OI=1   take profit on the turn only from +15 % and with the OI sign.
  OI_LOCK_AT=30        profit lock from +30 % (default 20).
  OI_TIME_STOP=45      out if the trade is not +5 % after 45 min ("not working").
  The option's own 5-min chart (screener/oi_optchart.py, all off unless set):
  OI_TRAIL_AT=20       take-profit on the turn, profit lock and opposite alert candle are off. Below +20 %: stock
                       back past the stop, hard stop −25 % (and OI_SL_ORDER / OI_TIME_STOP if set). Once +20 %: the
                       stock stop is off too; out when an option 5-min candle closes below its Supertrend (10, 2).
                       Hard stop −25 % and 15:15 always. Pushes 📈 TRAILING when it starts.
  OI_OPT_TREND=1       buy only when the option's last closed 5-min candle is above its Supertrend and its VWAP.
  OI_CONFIRM=1         don't buy on the breakout scan: the next 5-min candle of the stock must also close beyond
                       the level with the option's candle green → buy, else cancelled (OI_CONFIRM_BARS=1).
  OI_MAX_INDEX_MOVE=1  no new order once NIFTY is already ≥ 1 % from yesterday's close in the trade's direction.
  OI_LAST_ORDER=1230   (existing) no new orders from 12:30 instead of 14:30.
  strong = the old trigger below (STRONG vs yesterday's close, then the rules).
Order rules for OI_TRIGGER=strong (screener/oi_rules.py, OI_NEW_RULES=1 default; 0 = buy every new signal):
  before 09:40      EARLY — decided at the first scan from 09:40 where the stock is still STRONG
  NIFTY             up ≥ 0.5 % and above its open → no PE; down ≥ 0.5 % and below → no CE
  futures           current + next month OI together vs yesterday: CE long buildup, PE short buildup
                    (OI_FUT_MODE=expiry7: current month only until the last 7 trading days to expiry)
  levels            CPR today / day −1 / day −2, last 2 days' highs / lows, opening range, 15-min zones,
                    OI walls — one within 1 % → WAITING; each scan: a 10-min close beyond it → BUY,
                    held (1 % the wrong way) / OI turned (score ≤ 2) / 15:00 → CANCELLED
  15:00 or later    no order
Liquidity: ATM option spread ≤ OI_MAX_SPREAD % (default 3). OI_LIQUID_TOP=N: only the top N stocks by
  the previous day's traded value of their ATM ±2 options (CE + PE) can signal (0 = all, default).
Pushes: BUY, WAITING and their follow-ups (BREAK → BUY, CANCELLED). WATCH / EARLY only in the
log and the evening report (OI_PUSH_ALL=1 pushes those too).

Each run:
  1. F&O stock list + nearest-expiry options / futures from Kite (cached per day)
  2. Quotes: stock, futures, and CE + PE for ATM ±10 strikes (≈ 18 quote calls, ~20 s)
  3. Snapshot saved to data/oi/<date>/<HHMM>.csv.gz (the last one of the day is the next
     day's "change since yesterday" base, like Sensibull's OI-change chart)
  4. screener/oi_monitor scores every stock; a stock is pushed once per side per day

Cron (Subba's machine, separate worktree /root/oimon — the trading bot is untouched):
  */10 3-10 * * 1-5 cd /root/oimon && /root/venv/bin/python scripts/oi_monitor_bot.py >> oi_monitor.log 2>&1
  (UTC; the script itself only runs 09:20–15:30 IST)

Manual:
  python scripts/oi_monitor_bot.py --force --dry-run      # scan now, print, no push
  python scripts/oi_monitor_bot.py --force --show SBIN    # one stock's strike table and checks
  python scripts/oi_monitor_bot.py --force --dry-run --all  # every F&O stock: OI change, scores, walls
  python scripts/oi_monitor_bot.py --test-order CRUDEOIL    # test ATM CE order (half price) + push
"""

import argparse
import datetime
import gzip
import json
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

import pandas as pd
import requests
from kiteconnect import KiteConnect

from screener import levels
from screener import oi_monitor as om
from screener import oi_entry
from screener import oi_start
from screener import oi_exit
from screener import oi_optchart
from screener import alert_candle as ac
from screener import oi_rules as rules

ROOT = pathlib.Path(__file__).parent.parent
DATA = ROOT / "data" / "oi"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
STRIKES_EACH_SIDE = 10
INDEXES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}
RUN_FROM, RUN_TO = datetime.time(9, 20), datetime.time(15, 31)
RECENT_MIN = 18          # "recent" = the snapshot at least this many minutes old
KEEP_DAYS = 30
ORDER_UNTIL = datetime.time(15, 0)   # no new orders after this
MIN_DAYS_TO_EXPIRY = 4               # NRML: no order this close to expiry (physical settlement)
PUSH_MAX_BYTES = 3500


def env() -> dict:
    e = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                e[k.strip()] = v.strip().strip('"').strip("'")
    return e


def _quote_part(kite: KiteConnect, keys: list[str], bad: list) -> dict:
    """One quote call; when Kite refuses it (a 400 on one batch every scan, 12 Nov), split it in
    halves down to the single contract that breaks it, so the rest of the batch is kept."""
    err = None
    for _ in range(2):
        try:
            r = kite.quote(keys)
            time.sleep(1.05)                     # Kite quote limit: 1 request / second
            return r
        except Exception as ex:
            err = ex
            time.sleep(1.05)
    if len(keys) == 1:
        bad.append(keys[0])
        print(f"  quote failed for {keys[0]}: {str(err)[:90]} — skipped today")
        return {}
    mid = len(keys) // 2
    return {**_quote_part(kite, keys[:mid], bad), **_quote_part(kite, keys[mid:], bad)}


def quotes(kite: KiteConnect, keys: list[str]) -> dict:
    skip_p = DATA / f"bad_quotes_{datetime.date.today()}.json"
    skip = set(json.loads(skip_p.read_text())) if skip_p.exists() else set()
    keys = [k for k in keys if k not in skip]
    out, bad = {}, []
    for i in range(0, len(keys), 500):
        out.update(_quote_part(kite, keys[i:i + 500], bad))
    if bad:
        DATA.mkdir(parents=True, exist_ok=True)
        for old in DATA.glob("bad_quotes_*.json"):
            if old != skip_p:
                old.unlink()
        skip_p.write_text(json.dumps(sorted(skip | set(bad))))
    return out


def universe(kite: KiteConnect, today: datetime.date) -> dict:
    """{name: {"fut": ts, "expiry": "YYYY-MM-DD", "opts": [[strike, CE ts, PE ts], ...]}}"""
    cache = DATA / f"universe_{today}.json"
    if cache.exists():
        uni = json.loads(cache.read_text())
        if all("lot" in v and "futs" in v and "next" in v for v in uni.values()):
            return uni
    rows = [r for r in kite.instruments("NFO") if r["name"] not in INDEXES and r["expiry"] >= today]
    uni: dict = {}
    by_name: dict = {}
    for r in rows:
        by_name.setdefault(r["name"], []).append(r)
    for name, rs in by_name.items():
        opt_exp = sorted({r["expiry"] for r in rs if r["instrument_type"] in ("CE", "PE")})
        fut = sorted((r for r in rs if r["instrument_type"] == "FUT"), key=lambda r: r["expiry"])
        if not opt_exp or not fut:
            continue
        exp = opt_exp[0]
        legs: dict = {}
        for r in rs:
            if r["expiry"] == exp and r["instrument_type"] in ("CE", "PE"):
                legs.setdefault(float(r["strike"]), {})[r["instrument_type"]] = r["tradingsymbol"]
        opts = [[k, v["CE"], v["PE"]] for k, v in sorted(legs.items()) if "CE" in v and "PE" in v]
        if len(opts) >= 2 * om.NEAR + 1:
            nxt = None                                   # next month's options (OI_ROLL_DAYS buys these near expiry)
            if len(opt_exp) > 1:
                nlegs: dict = {}
                nlot = 0
                for r in rs:
                    if r["expiry"] == opt_exp[1] and r["instrument_type"] in ("CE", "PE"):
                        nlegs.setdefault(float(r["strike"]), {})[r["instrument_type"]] = r["tradingsymbol"]
                        nlot = nlot or int(r.get("lot_size") or 0)
                nopts = [[k, v["CE"], v["PE"]] for k, v in sorted(nlegs.items()) if "CE" in v and "PE" in v]
                if nopts:
                    nxt = {"expiry": str(opt_exp[1]), "opts": nopts, "lot": nlot or int(fut[0].get("lot_size") or 1)}
            uni[name] = {"fut": fut[0]["tradingsymbol"], "expiry": str(exp), "opts": opts,
                         "lot": int(fut[0].get("lot_size") or 1),
                         "futs": [[int(f.get("instrument_token") or 0), str(f["expiry"])] for f in fut[:2]],
                         "next": nxt}
    DATA.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(uni))
    for old in DATA.glob("universe_*.json"):
        if old != cache:
            old.unlink()
    return uni


def nse_tokens(kite: KiteConnect, today: datetime.date) -> dict:
    """NSE symbol → instrument token, cached per day (only read when a signal needs candles)."""
    cache = DATA / f"nse_tokens_{today}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    toks = {r["tradingsymbol"]: r["instrument_token"] for r in kite.instruments("NSE") if r["segment"] == "NSE"}
    DATA.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(toks))
    for old in DATA.glob("nse_tokens_*.json"):
        if old != cache:
            old.unlink()
    return toks


def snapshot(kite: KiteConnect, uni: dict) -> tuple[pd.DataFrame, datetime.date | None]:
    names = sorted(uni)
    under = quotes(kite, [f"NSE:{n}" for n in names] + [f"NFO:{uni[n]['fut']}" for n in names])
    last_dates = [q.get("last_trade_time") for q in under.values() if q.get("last_trade_time")]
    traded = max(last_dates).date() if last_dates else None

    want, meta = [], {}
    for n in names:
        s = under.get(f"NSE:{n}", {})
        f = under.get(f"NFO:{uni[n]['fut']}", {})
        spot = float(s.get("last_price") or f.get("last_price") or 0)
        if spot <= 0:
            continue
        opts = uni[n]["opts"]
        i = min(range(len(opts)), key=lambda j: abs(opts[j][0] - spot))
        pick = opts[max(0, i - STRIKES_EACH_SIDE): i + STRIKES_EACH_SIDE + 1]
        meta[n] = {"spot": spot,
                   "spot_close": float((s.get("ohlc") or {}).get("close") or (f.get("ohlc") or {}).get("close") or 0),
                   "fut_ltp": float(f.get("last_price") or 0),
                   "fut_close": float((f.get("ohlc") or {}).get("close") or 0),
                   "fut_oi": float(f.get("oi") or 0), "pick": pick,
                   "vwap": float(s.get("average_price") or 0),
                   "day_high": float((s.get("ohlc") or {}).get("high") or 0),
                   "day_low": float((s.get("ohlc") or {}).get("low") or 0),
                   "stock_volume": float(s.get("volume") or 0)}
        for k, ce, pe in pick:
            want += [f"NFO:{ce}", f"NFO:{pe}"]

    oq = quotes(kite, want)
    rows = []
    for n, mt in meta.items():
        for k, ce, pe in mt["pick"]:
            for typ, ts in (("CE", ce), ("PE", pe)):
                q = oq.get(f"NFO:{ts}")
                if not q:
                    continue
                d = q.get("depth") or {}
                bid = (d.get("buy") or [{}])[0].get("price") or 0
                ask = (d.get("sell") or [{}])[0].get("price") or 0
                rows.append({"name": n, "strike": k, "type": typ, "ts": ts,
                             "oi": float(q.get("oi") or 0), "ltp": float(q.get("last_price") or 0),
                             "bid": float(bid), "ask": float(ask), "volume": float(q.get("volume") or 0),
                             "spot": mt["spot"], "spot_close": mt["spot_close"], "fut_ltp": mt["fut_ltp"],
                             "fut_close": mt["fut_close"], "fut_oi": mt["fut_oi"], "vwap": mt["vwap"],
                             "day_high": mt["day_high"], "day_low": mt["day_low"],
                             "stock_volume": mt["stock_volume"]})
    return pd.DataFrame(rows), traded


def snap_files(day: datetime.date) -> list[pathlib.Path]:
    return sorted((DATA / str(day)).glob("*.csv.gz"))


def load(p: pathlib.Path | None) -> pd.DataFrame | None:
    return pd.read_csv(p) if p else None


def base_and_recent(today: datetime.date, now_hm: str) -> tuple[pathlib.Path | None, pathlib.Path | None]:
    days = sorted(d for d in DATA.iterdir() if d.is_dir() and d.name < str(today)) if DATA.exists() else []
    prev = [f for d in reversed(days) for f in [snap_files(datetime.date.fromisoformat(d.name))] if f]
    todays = [f for f in snap_files(today) if f.name[:4] != now_hm]
    base = prev[0][-1] if prev else (todays[0] if todays else None)
    cut = datetime.datetime.strptime(now_hm, "%H%M") - datetime.timedelta(minutes=RECENT_MIN)
    old = [f for f in todays if f.name[:4] <= cut.strftime("%H%M")]
    recent = old[-1] if old else (todays[0] if todays else None)
    return base, recent


def tick(x: float, size: float = 0.05) -> float:
    return round(round(x / size) * size, 2)


def buy_atm(kite: KiteConnect, r: dict, snap: pd.DataFrame, lot: int, lots: int,
            product: str = "NRML", sl_pct: float = 20.0, tgt_pct: float = 40.0,
            gtt: bool = False, exchange: str = "NFO", tick_size: float = 0.05,
            price_factor: float = 1.005, out: dict | None = None,
            ts: str | None = None, ref: float | None = None) -> str:
    """BUY lots × lot of the signal's ATM option: LIMIT just above the ask. `out` (if given) gets
    ts / qty / fill / gtt_id of a filled order, for the exit manager.

    NRML (default): held overnight. gtt=True adds an OCO GTT once filled — stop sl_pct
    below the fill, target tgt_pct above; off by default (stop / target managed by hand).
    MIS: intraday, Zerodha squares it off ~15:20.
    An order not filled within ~8 s is cancelled. Returns a result line for the push."""
    if ts is None:                                      # the signal's own contract, priced from the snapshot
        row = snap[(snap["name"] == r["name"]) & (snap["strike"] == r["option"]["strike"])
                   & (snap["type"] == r["signal"])]
        if not len(row):
            return "order: contract not found"
        o = row.iloc[0]
        ts = o["ts"]
        ref = max(float(o["ask"] or 0), float(o["ltp"] or 0))
    if not ref:
        return f"order ✗ {ts} — no price"
    price, qty = max(tick_size, tick(ref * price_factor, tick_size)), lot * lots
    prod = kite.PRODUCT_MIS if product == "MIS" else kite.PRODUCT_NRML
    try:
        oid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=exchange,
                               tradingsymbol=ts, transaction_type=kite.TRANSACTION_TYPE_BUY,
                               quantity=qty, product=prod, order_type=kite.ORDER_TYPE_LIMIT,
                               price=price, tag="oimon")
    except Exception as ex:
        return f"order ✗ {ts} {qty} @ ₹{price:g} {product} — {ex}"
    status, why, fill = "PLACED", "", 0.0
    for _ in range(4):
        time.sleep(2)
        try:
            h = kite.order_history(oid)[-1]
            status, why = h.get("status", status), h.get("status_message") or ""
            fill = float(h.get("average_price") or 0)
            if status in ("COMPLETE", "REJECTED", "CANCELLED"):
                break
        except Exception:
            pass
    if status not in ("COMPLETE", "REJECTED", "CANCELLED"):
        try:
            kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=oid)
            status, why = "CANCELLED", "not filled in 8 s"
        except Exception as ex:
            why = f"still open, cancel failed: {ex}"
    if status != "COMPLETE":
        return f"order ✗ {ts} {qty} @ ₹{price:g} {product} — {status}" + (f": {why}" if why else "")
    fill = fill or price
    if out is not None:
        out.update({"ts": ts, "qty": qty, "fill": fill, "exchange": exchange})
    txt = f"order ✓ {ts} {qty} @ ₹{fill:g} {product} — COMPLETE"
    if product == "MIS":
        return txt + " (no stop: MIS square-off ~15:20)"
    if not gtt:
        return txt + " — set your stop loss / target in Kite"
    sl, tgt = tick(fill * (1 - sl_pct / 100), tick_size), tick(fill * (1 + tgt_pct / 100), tick_size)
    leg = lambda px: {"transaction_type": kite.TRANSACTION_TYPE_SELL, "quantity": qty,
                      "product": kite.PRODUCT_NRML, "order_type": kite.ORDER_TYPE_LIMIT, "price": px}
    try:
        g = kite.place_gtt(trigger_type=kite.GTT_TYPE_OCO, tradingsymbol=ts, exchange=exchange,
                           trigger_values=[sl, tgt], last_price=fill,
                           orders=[leg(max(tick_size, tick(sl * 0.95, tick_size))), leg(tick(tgt * 0.99, tick_size))])
        gid = g.get("trigger_id") if isinstance(g, dict) else g
        if out is not None:
            out["gtt_id"] = gid
        return txt + f"\n   GTT {gid}: stop ₹{sl:g} (−{sl_pct:g}%) · target ₹{tgt:g} (+{tgt_pct:g}%)"
    except Exception as ex:
        return txt + f"\n   ⚠️ GTT FAILED ({ex}) — SET A STOP LOSS IN KITE NOW"


def place_sl(kite: KiteConnect, ts: str, qty: int, fill: float, pct: float, product: str,
             exchange: str = "NFO") -> tuple[str | None, str]:
    """A real stop-loss SELL in Kite right after a fill: SL (stop-limit), trigger pct % below the fill,
    limit 5 % under the trigger so it fills on a fast fall. → (order id | None, text for the push)."""
    trig = max(0.05, tick(fill * (1 - pct / 100)))
    lim = max(0.05, tick(trig * 0.95))
    try:
        oid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=exchange, tradingsymbol=ts,
                               transaction_type=kite.TRANSACTION_TYPE_SELL, quantity=qty,
                               product=kite.PRODUCT_MIS if product == "MIS" else kite.PRODUCT_NRML,
                               order_type=kite.ORDER_TYPE_SL, price=lim, trigger_price=trig, tag="oimon")
        return str(oid), f"stop-loss order in Kite: trigger ₹{trig:g} (−{pct:g}%), limit ₹{lim:g}"
    except Exception as ex:
        return None, f"⚠️ stop-loss order failed ({ex}) — the bot's own −{pct:g}% check is the stop"


def sell_option(kite: KiteConnect, ts: str, qty: int, product: str, exchange: str = "NFO",
                gtt_id=None) -> tuple[bool, str]:
    """Exit a bot trade: delete its GTT (if any), LIMIT SELL at LTP − 2 %, wait ~8 s, cancel if open."""
    if gtt_id:
        try:
            kite.delete_gtt(int(gtt_id))
        except Exception:
            pass
    try:
        ltp = float(kite.ltp([f"{exchange}:{ts}"])[f"{exchange}:{ts}"]["last_price"])
        prod = kite.PRODUCT_MIS if product == "MIS" else kite.PRODUCT_NRML
        oid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=exchange, tradingsymbol=ts,
                               transaction_type=kite.TRANSACTION_TYPE_SELL, quantity=qty, product=prod,
                               order_type=kite.ORDER_TYPE_LIMIT, price=max(0.05, tick(ltp * 0.98)), tag="oimon")
    except Exception as ex:
        return False, f"sell failed: {ex}"
    for _ in range(4):
        time.sleep(2)
        try:
            h = kite.order_history(oid)[-1]
            if h.get("status") == "COMPLETE":
                return True, f"sold {qty} @ ₹{float(h.get('average_price') or 0):g}"
            if h.get("status") in ("REJECTED", "CANCELLED"):
                return False, f"sell {h.get('status')}: {h.get('status_message') or ''}"
        except Exception:
            pass
    try:
        kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=oid)
    except Exception:
        pass
    return False, "sell not filled in 8 s — cancelled, retry next scan"


def test_order(kite: KiteConnect, e: dict, name: str, side: str, fill: bool, today: datetime.date) -> None:
    """Run the real order + push path on one instrument's ATM option (CRUDEOIL → MCX, else NFO).
    Default price is half the market so it never fills (it shows in Kite, then is cancelled
    after 8 s); --fill places it at the real price."""
    name = name.upper()
    exch = "MCX" if name in ("CRUDEOIL", "CRUDEOILM", "NATURALGAS", "GOLD", "GOLDM", "SILVER", "SILVERM") else "NFO"
    rows = [r for r in kite.instruments(exch) if r["name"] == name and r["expiry"] >= today]
    opts = [r for r in rows if r["instrument_type"] in ("CE", "PE")]
    futs = sorted((r for r in rows if r["instrument_type"] == "FUT"), key=lambda r: r["expiry"])
    if not opts or not futs:
        print(f"{name}: no options / futures on {exch}")
        return
    exp = min(r["expiry"] for r in opts)
    opts = [r for r in opts if r["expiry"] == exp]
    fq = kite.quote([f"{exch}:{futs[0]['tradingsymbol']}"])[f"{exch}:{futs[0]['tradingsymbol']}"]
    spot = float(fq["last_price"])
    atm = min({float(r["strike"]) for r in opts}, key=lambda k: abs(k - spot))
    leg = next(r for r in opts if float(r["strike"]) == atm and r["instrument_type"] == side)
    q = kite.quote([f"{exch}:{leg['tradingsymbol']}"])[f"{exch}:{leg['tradingsymbol']}"]
    d = q.get("depth") or {}
    snap = pd.DataFrame([{"name": name, "strike": atm, "type": side, "ts": leg["tradingsymbol"],
                          "ltp": float(q.get("last_price") or 0),
                          "ask": float((d.get("sell") or [{}])[0].get("price") or 0)}])
    r = {"name": name, "signal": side, "option": {"strike": atm}}
    lot = int(leg.get("lot_size") or 1)
    print(f"TEST {name} fut {futs[0]['tradingsymbol']} {spot:g} → ATM {atm:g} {side} {leg['tradingsymbol']} "
          f"LTP ₹{snap['ltp'][0]:g} ask ₹{snap['ask'][0]:g} lot {lot} ({exch}, expiry {exp})")
    res = buy_atm(kite, r, snap, lot, 1, "NRML", exchange=exch,
                  tick_size=float(leg.get("tick_size") or 0.05), price_factor=1.005 if fill else 0.5)
    body = (f"🧪 TEST — {'🟢' if side == 'CE' else '🔴'} {name} {spot:g} — BUY {atm:g} {side} "
            f"@ ₹{snap['ltp'][0]:g}\n   {res}"
            + ("" if fill else "\n   (test price: half the market — not meant to fill)"))
    print(body)
    topic = e.get("OI_NTFY_TOPIC") or e.get("NTFY_TOPIC", "")
    if topic:
        push(topic, f"OI monitor TEST {name}", body)
        print("pushed to ntfy")


def push(topic: str, title: str, body: str) -> None:
    parts, cur = [], ""
    for line in body.split("\n\n"):
        if cur and len((cur + "\n\n" + line).encode()) > PUSH_MAX_BYTES:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n\n{line}" if cur else line
    if cur:
        parts.append(cur)
    for i, p in enumerate(parts, 1):
        t = title + (f" ({i}/{len(parts)})" if len(parts) > 1 else "")
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=p.encode(),
                          headers={"Title": t.encode(), "Priority": "high", "Tags": "chart_with_upwards_trend"},
                          timeout=10)
        except Exception as ex:
            print(f"  ntfy failed: {ex}")
        time.sleep(1)


def show(a: dict, now: pd.DataFrame, base: pd.DataFrame | None) -> None:
    g = now[now["name"] == a["name"]]
    b = base[base["name"] == a["name"]] if base is not None else g
    m = g.merge(b[["strike", "type", "oi"]], on=["strike", "type"], how="left", suffixes=("", "_b"))
    m["chg"] = m["oi"] - m["oi_b"].fillna(m["oi"])
    t = m.pivot_table(index="strike", columns="type", values=["oi", "chg"], aggfunc="sum")
    print(f"\n{a['name']} {a['spot']:g} ({a['price_pct']:+.2f}%)  ATM {a['atm']:g}  fut {a['fut']} {a['fut_pct']:+.2f}%")
    print(f"{'strike':>9} {'call OI':>10} {'call chg':>10} {'put OI':>10} {'put chg':>10}")
    for k, r in t.iterrows():
        mark = " ◀ ATM" if k == a["atm"] else ""
        print(f"{k:>9g} {r[('oi', 'CE')]:>10,.0f} {r[('chg', 'CE')]:>+10,.0f} "
              f"{r[('oi', 'PE')]:>10,.0f} {r[('chg', 'PE')]:>+10,.0f}{mark}")
    print(f"near ATM: calls {om.fmt_oi(a['call_chg'])} ({a['call_pct']:+.1f}%), puts {om.fmt_oi(a['put_chg'])} "
          f"({a['put_pct']:+.1f}%) · call wall {a['call_wall']} · put wall {a['put_wall']}")
    for side in ("ce", "pe"):
        print(f"{side.upper()} score {a[side + '_score']}/6: " +
              ", ".join(f"{'✓' if v else '✗'} {k}" for k, v in a[side + "_checks"].items()))
    print(f"signal: {a['signal'] or 'none'}  option: {a['option']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="run outside 09:20–15:30 IST")
    ap.add_argument("--dry-run", action="store_true", help="print only: no push, no signal state")
    ap.add_argument("--show", metavar="NAME", help="print one stock's strike table and checks")
    ap.add_argument("--all", action="store_true", help="print a summary line for every F&O stock")
    ap.add_argument("--test-order", metavar="NAME", help="place a test ATM order + push (e.g. CRUDEOIL)")
    ap.add_argument("--side", default="CE", choices=["CE", "PE"], help="--test-order side")
    ap.add_argument("--fill", action="store_true", help="--test-order at the real price (it will fill)")
    a = ap.parse_args()

    now = datetime.datetime.now(IST)
    today, hm = now.date(), now.strftime("%H%M")
    if not (a.force or a.test_order) and (now.weekday() >= 5 or not RUN_FROM <= now.time() <= RUN_TO):
        return
    e = env()
    kite = KiteConnect(e.get("KITE_API_KEY", ""))
    kite.set_access_token(e.get("KITE_ACCESS_TOKEN", ""))

    if a.test_order:
        test_order(kite, e, a.test_order, a.side, a.fill, today)
        return

    t0 = time.time()
    uni = universe(kite, today)
    snap, traded = snapshot(kite, uni)
    if snap.empty:
        print(f"[{now:%H:%M}] no data")
        return
    if traded and traded != today and not a.force:
        print(f"[{now:%H:%M}] market closed today (last trade {traded}) — nothing saved")
        return
    day_dir = DATA / str(today)
    day_dir.mkdir(parents=True, exist_ok=True)
    base_p, recent_p = base_and_recent(today, hm)
    with gzip.open(day_dir / f"{hm}.csv.gz", "wt") as fh:
        snap.to_csv(fh, index=False)
    base, recent = load(base_p), load(recent_p)

    om.MAX_SPREAD_PCT = float(e.get("OI_MAX_SPREAD") or om.MAX_SPREAD_PCT)
    om.FRESH_REQUIRED = e.get("OI_FRESH", "1") == "1"     # STRONG needs the last ~20 min to agree
    res = om.analyse_all(snap, base, recent)
    liquid_top = int(e.get("OI_LIQUID_TOP") or 0)       # 0 = every F&O stock can signal
    liquid_ok = None
    if liquid_top:
        lq_p = day_dir / "liquid.csv"
        if lq_p.exists():
            rank = pd.read_csv(lq_p)
        else:
            prev = [f for d in sorted(DATA.iterdir()) if d.is_dir() and d.name[:2] == "20" and d.name < str(today)
                    for f in [snap_files(datetime.date.fromisoformat(d.name))] if f]
            rank = om.liquid_rank(load(prev[-1][-1])) if prev else None
            if rank is not None:
                rank.to_csv(lq_p, index=False)
        if rank is None:
            print("  liquid list: no previous-day snapshot with volume — every stock allowed today")
        else:
            ok_names = set(rank[rank["rank"] <= liquid_top]["name"])
            liquid_ok = ok_names
            dropped = [r["name"] for r in res if r.get("signal") and r["name"] not in ok_names]
            for r in res:
                if r.get("signal") and r["name"] not in ok_names:
                    r["signal"] = None
            if dropped:
                print(f"  illiquid (not in yesterday's top {liquid_top} by ATM±2 option value): {', '.join(dropped)}")
    strong = [r for r in res if r.get("signal")]
    print(f"[{now:%H:%M}] {snap['name'].nunique()} stocks, {len(snap)} contracts in {time.time() - t0:.0f}s · "
          f"base {base_p.parent.name + '/' + base_p.name if base_p else 'none (first snapshot)'} · "
          f"recent {recent_p.name if recent_p else 'none'} · strong CE {sum(r['signal'] == 'CE' for r in strong)}"
          f" PE {sum(r['signal'] == 'PE' for r in strong)}")

    if a.all:
        ok = sorted((r for r in res if "error" not in r), key=lambda r: -max(r["ce_score"], r["pe_score"]))
        print(f"\n{'stock':<12}{'price':>9}{'chg%':>7}{'calls ATM':>11}{'puts ATM':>10}  {'futures':<15}"
              f"{'CE':>3}{'PE':>4}  {'call wall':>9}{'put wall':>9}  signal")
        for r in ok:
            print(f"{r['name']:<12}{r['spot']:>9g}{r['price_pct']:>+7.2f}{r['call_pct']:>+10.1f}%{r['put_pct']:>+9.1f}%"
                  f"  {r['fut']:<15}{r['ce_score']:>3}{r['pe_score']:>4}  {r['call_wall'] or 0:>9g}"
                  f"{r['put_wall'] or 0:>9g}  {('STRONG ' + r['signal']) if r['signal'] else ''}")
        bad = [r["name"] for r in res if "error" in r]
        if bad:
            print(f"errors: {', '.join(bad)}")

    if a.show:
        hit = [r for r in res if r["name"] == a.show.upper() and "error" not in r]
        if hit:
            show(hit[0], snap, base)
        else:
            print(f"{a.show.upper()} not found")

    state_p = day_dir / "sent.json"
    sent = json.loads(state_p.read_text()) if state_p.exists() else {}
    early, armed = sent.setdefault("_early", {}), sent.setdefault("_armed", {})
    use_rules = e.get("OI_NEW_RULES", "1") == "1"
    rules.WEAK_OK = e.get("OI_FUT_WEAK", "1") == "1"     # CE also on short covering, PE on long unwinding
    rules.FUT_MODE = e.get("OI_FUT_MODE", "combined")   # expiry7 = current month until 7 days to expiry
    push_all = e.get("OI_PUSH_ALL", "0") == "1"
    new = [r for r in strong if sent.get(r["name"]) != r["signal"]]
    auto = e.get("OI_AUTO_TRADE", "0") == "1" and not a.dry_run
    max_orders = int(e.get("OI_MAX_ORDERS") or 5)
    lots = max(1, int(e.get("OI_LOTS") or 1))
    n_orders = int(sent.get("_orders", 0))
    product = "MIS" if e.get("OI_PRODUCT", "NRML").upper() == "MIS" else "NRML"
    sl_pct = float(e.get("OI_SL_PCT") or 20)
    tgt_pct = float(e.get("OI_TARGET_PCT") or 40)
    use_gtt = e.get("OI_GTT", "0") == "1"
    days_left = lambda u: (datetime.date.fromisoformat(u["expiry"]) - today).days
    roll_days = int(float(e.get("OI_ROLL_DAYS") or 0))   # e.g. 4: under 4 days to expiry → next month's ATM
    by_name = {r["name"]: r for r in res if "error" not in r}
    naive = now.replace(tzinfo=None, second=0, microsecond=0)
    hm4 = now.strftime("%H%M")
    pushes: list[str] = []          # what goes to ntfy this scan
    logs: list[str] = []            # log only (WATCH / EARLY, unless OI_PUSH_ALL=1)

    def order(r: dict, out: dict | None = None) -> str:
        """Place the order for r (signal side, ATM strike) — or say why not."""
        nonlocal n_orders
        if not auto:
            return "no order — OI_AUTO_TRADE is off"
        if hm4 >= rules.ORDER_UNTIL:
            return "no order — 15:00 or later"
        u = uni[r["name"]]
        if roll_days and days_left(u) < roll_days:       # near expiry: buy next month's ATM instead
            nx = u.get("next")
            if not nx:
                return f"no order — expiry {u['expiry']} near and no next-month options for {r['name']}"
            if n_orders >= max_orders:
                return f"no order — {max_orders} orders already today (OI_MAX_ORDERS)"
            k = min(nx["opts"], key=lambda o: abs(o[0] - float(r["option"]["strike"])))
            ts_n = k[1] if r["signal"] == "CE" else k[2]
            try:
                q = kite.quote([f"NFO:{ts_n}"])[f"NFO:{ts_n}"]
                ask_n = float(((q.get("depth") or {}).get("sell") or [{}])[0].get("price") or 0)
                ref_n = max(ask_n, float(q.get("last_price") or 0))
            except Exception as ex:
                return f"no order — {ts_n} quote failed: {ex}"
            n_orders += 1
            if out is not None:
                out["roll"] = True
            return (f"⤴ rolled to {nx['expiry']} (this month's {u['expiry']} is {days_left(u)} day(s) away) · "
                    + buy_atm(kite, r, snap, int(nx.get("lot") or 1), lots, product, sl_pct, tgt_pct, use_gtt,
                              out=out, ts=ts_n, ref=ref_n))
        if product == "NRML" and days_left(u) < MIN_DAYS_TO_EXPIRY:
            return (f"no order — expiry {u['expiry']} is under {MIN_DAYS_TO_EXPIRY} days away "
                    f"(stock options settle physically; OI_ROLL_DAYS={MIN_DAYS_TO_EXPIRY} buys next month instead)")
        if n_orders >= max_orders:
            return f"no order — {max_orders} orders already today (OI_MAX_ORDERS)"
        n_orders += 1
        return buy_atm(kite, r, snap, int(uni[r["name"]].get("lot") or 1), lots, product, sl_pct, tgt_pct, use_gtt,
                       out=out)

    def atm_r(name: str, side: str) -> dict | None:
        """A minimal signal dict (ATM strike now) for an armed stock that may no longer be STRONG."""
        g = snap[snap["name"] == name]
        if g.empty:
            return None
        spot = float(g["spot"].iloc[0])
        return {"name": name, "signal": side, "spot": spot,
                "option": {"strike": min(g["strike"].unique(), key=lambda k: abs(k - spot))}}

    trigger = e.get("OI_TRIGGER", "start").lower()     # start = buy when a move begins (screener/oi_start.py)
    last_order = e.get("OI_LAST_ORDER", "1430")          # start trigger: no new orders from this time
    if trigger == "start":
        files = [f for f in snap_files(today) if f.name[:4] <= hm]
        prev_p = oi_start.snap_ago(files, hm, oi_start.WINDOW_MIN)
        window = [pd.read_csv(f, usecols=["name", "spot"]) for f in oi_start.range_files(files, hm)]
        context = {r["name"]: r for r in res if "error" not in r}
        context["_prev_hm"] = prev_p.name[:4] if prev_p else hm
        prev_df = load(prev_p)
        found = oi_start.starts(snap, prev_df, window, context, hm)
        # ── manage open start trades (screener/oi_exit.py): take profit when the move turns, stop, 15:15
        trades = sent.setdefault("_trades", {})
        alert_mode = e.get("OI_ALERT_EXIT", "profit").lower()   # profit (default) / any / 0
        no_chase = e.get("OI_NO_CHASE", "1") == "1"
        m5_cache: dict = {}
        _kd: dict = {}

        def m5_of(name: str):
            """Closed 5-min candles of the stock (last ~4 days), fetched only for stocks that need them."""
            if name not in m5_cache:
                try:
                    if "kd" not in _kd:
                        _kd["kd"] = rules.KiteData(kite, tokens=nse_tokens(kite, today))
                    df = _kd["kd"].candles(name, "5minute", today - datetime.timedelta(days=4), today)
                    m5_cache[name] = (df[df.index + pd.Timedelta(minutes=5) <= pd.Timestamp(naive)]
                                      if df is not None and len(df) else None)
                except Exception as ex:
                    logs.append(f"{name}: 5-min candles n/a ({ex})")
                    m5_cache[name] = None
            return m5_cache[name]

        def alert_check(tr: dict) -> str | None:
            """A new opposite-alert break since the entry (screener/alert_candle.py) → the reason, or None."""
            m5 = m5_of(tr["name"])
            if m5 is None or "last_prem" not in tr:
                return None
            since = pd.Timestamp(datetime.datetime.combine(today, datetime.time(int(tr["opened"][:2]),
                                                                                int(tr["opened"][2:]))))
            br = [b for b in ac.exit_breaks(m5, tr["side"], since) if str(b) > tr.get("alert_seen", "")]
            if not br:
                return None
            tr["alert_seen"] = str(br[-1])
            if tr.get("mode") == "equity":
                g = (1 if tr["side"] == "CE" else -1) * (tr["last_spot"] / tr["entry"] - 1) * 100
                need = oi_exit.EQ_MIN_PROFIT_PCT
            else:
                g = (tr["last_prem"] / tr["entry"] - 1) * 100
                need = oi_exit.MIN_PROFIT_PCT
            if alert_mode == "profit" and g < need:
                return None
            return f"opposite 5-EMA alert candle broke at {br[-1]:%H:%M} — the move turned ({g:+.1f}%)"
        manage = e.get("OI_EXIT", "1") == "1"
        oi_exit.EXIT_BY = e.get("OI_EXIT_BY", oi_exit.EXIT_BY)
        oi_exit.SL_PCT = float(e.get("OI_SL_ORDER") or 0)          # e.g. 15: real SL order + backstop check
        oi_exit.TP_MIN = float(e.get("OI_TP_MIN") or 0)            # e.g. 15: take profit on the turn from +15 %
        oi_exit.TP_NEED_OI = e.get("OI_TP_NEED_OI", "0") == "1"    # … and the OI sign must be one of the two
        oi_exit.TIME_STOP = int(float(e.get("OI_TIME_STOP") or 0))  # e.g. 45: out if not +5 % after 45 min
        oi_exit.LOCK_AT_PCT = float(e.get("OI_LOCK_AT") or oi_exit.LOCK_AT_PCT)
        oi_exit.TRAIL_AT = float(e.get("OI_TRAIL_AT") or 0)         # e.g. 20: from +20 % trail on the option chart
        oc = oi_optchart.OptCharts(kite, today, naive)               # option 5-min candles (screener/oi_optchart.py)

        def opt_m5(ts, exchange: str = "NFO"):
            try:
                return oc.m5(ts, exchange)
            except Exception as ex:
                logs.append(f"{ts}: option 5-min candles n/a ({ex})")
                return None

        def at_hm(hm_: str) -> pd.Timestamp:
            """The 5-min candle that starts at / after scan time HHMM."""
            t = datetime.datetime.combine(today, datetime.time(int(hm_[:2]), int(hm_[2:4])))
            return pd.Timestamp(t).floor("5min")
        held = None
        for key, tr in trades.items():
            if tr.get("closed") or not manage:
                continue
            if not tr.get("paper"):
                if held is None:
                    try:
                        held = {p["tradingsymbol"]: int(p.get("quantity") or 0) for p in kite.positions().get("net", [])}
                    except Exception:
                        held = {}
                if held and held.get(tr["ts"], 0) <= 0:
                    why_c = "closed outside the bot (sold by hand / GTT)"
                    if tr.get("sl_oid"):
                        try:
                            h = kite.order_history(tr["sl_oid"])[-1]
                            if h.get("status") == "COMPLETE":
                                px = float(h.get("average_price") or 0)
                                pct = (px / tr["entry"] - 1) * 100
                                why_c = f"stop-loss order filled @ ₹{px:g}"
                                tr.update({"exit": px, "pct": round(pct, 1)})
                                pushes.append(f"🛑 STOP — {tr['name']} {tr['ts']}: ₹{tr['entry']:g} → ₹{px:g} "
                                              f"({pct:+.1f}%)\n   the stop-loss order in Kite filled")
                        except Exception:
                            pass
                    tr.update({"closed": hm, "why": why_c})
                    logs.append(f"{tr['name']} {tr['side']}: position no longer held — {why_c}")
                    continue
            g_now = snap[snap["name"] == tr["name"]]
            g_prev = prev_df[prev_df["name"] == tr["name"]] if prev_df is not None else None
            if tr.get("roll") and not g_now.empty:             # next-month contract: not in the snapshot → quote it
                try:
                    q = kite.quote([f"NFO:{tr['ts']}"])[f"NFO:{tr['ts']}"]
                    bid = float(((q.get("depth") or {}).get("buy") or [{}])[0].get("price") or 0)
                    extra = g_now.iloc[[0]].copy()
                    extra["ts"], extra["bid"], extra["ltp"], extra["oi"] = tr["ts"], bid, float(q.get("last_price") or 0), 0
                    g_now = pd.concat([g_now, extra], ignore_index=True)
                except Exception as ex:
                    logs.append(f"{tr['name']} {tr['ts']}: quote failed ({ex}) — exit check next scan")
            was_trailing = tr.get("trailing")
            kind, why, prem = oi_exit.check(tr, g_now, g_prev, hm)
            if tr.get("trailing") and not was_trailing and not kind:
                pushes.append(f"📈 TRAILING — {tr['name']} {tr['ts']}: up {oi_exit.TRAIL_AT:g}%+ "
                              f"(₹{tr['entry']:g} → best ₹{tr['best_prem']:g}) — stock stop off, now exits when the "
                              f"option's 5-min candle closes below its Supertrend")
            if not kind and tr.get("trailing"):
                why_t = oi_optchart.trail_out(opt_m5(tr["ts"], tr.get("exchange", "NFO")), at_hm(tr["opened"]))
                if why_t and tr.get("last_prem"):
                    kind, why, prem = "profit", "trail: " + why_t, tr["last_prem"]
            if kind not in ("time", "stop") and alert_mode != "0" and not oi_exit.TRAIL_AT:
                why_a = alert_check(tr)                         # opposite 5-EMA alert candle broken
                if why_a and tr.get("last_prem"):
                    kind, why, prem = "profit", why_a, tr["last_prem"]
            if not kind:
                continue
            info = "paper trade"
            if not tr.get("paper") and tr.get("sl_oid"):          # the bot exits: take the SL order out first
                try:
                    kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=tr["sl_oid"])
                except Exception:
                    pass
                try:
                    q_now = {p["tradingsymbol"]: int(p.get("quantity") or 0)
                             for p in kite.positions().get("net", [])}.get(tr["ts"], 0)
                except Exception:
                    q_now = tr["qty"]
                if q_now <= 0:                                  # the SL order filled first: nothing left to sell
                    tr.update({"closed": hm, "why": "stop-loss order filled before the bot's exit"})
                    logs.append(f"{tr['name']} {tr['side']}: stop-loss order filled before the bot's exit")
                    continue
            if not tr.get("paper"):
                ok, info = sell_option(kite, tr["ts"], tr["qty"], product, tr.get("exchange", "NFO"), tr.get("gtt_id"))
                if not ok:
                    pushes.append(f"⚠️ EXIT FAILED — {tr['name']} {tr['ts']}: {why} — {info}")
                    continue
            pct = (prem / tr["entry"] - 1) * 100
            tr.update({"closed": hm, "why": why, "exit": prem, "pct": round(pct, 1)})
            icon = {"profit": "💰 TAKE PROFIT", "stop": "🛑 STOP", "time": "⏰ SQUARE-OFF"}[kind]
            pushes.append(f"{icon} — {tr['name']} {tr['ts']}: ₹{tr['entry']:g} → ₹{prem:g} ({pct:+.1f}%)\n"
                          f"   {why}\n   {info}")
        if liquid_ok is not None:
            found = [s for s in found if s["name"] in liquid_ok]
        started = sent.setdefault("_start", {})
        mk, dt = None, None
        order_from = e.get("OI_ORDER_FROM", "").replace(":", "")   # e.g. 1000: earlier starts are pushed, not ordered
        against_write = float(e.get("OI_AGAINST_WRITE") or 0)    # e.g. 1.5: day-type rule (0 = the old NIFTY block)
        entry_mode = e.get("OI_ENTRY", "start").lower()           # retest = arm the start, buy the pullback + new floor
        use_exhaust = e.get("OI_EXHAUST", "0") == "1"
        use_prem = e.get("OI_PREMIUM_CHECK", "0") == "1"
        sl_pct = float(e.get("OI_SL_ORDER") or 0)
        oi_entry.RETEST_UNTIL = e.get("OI_RETEST_UNTIL", oi_entry.RETEST_UNTIL).replace(":", "")
        oi_entry.RETEST_MIN = int(float(e.get("OI_RETEST_MIN") or oi_entry.RETEST_MIN))
        armed_s = sent.setdefault("_armed_start", {})
        opt_trend = e.get("OI_OPT_TREND", "0") == "1"                 # buy only when the option's chart is rising
        confirm = e.get("OI_CONFIRM", "0") == "1"                     # wait for the next 5-min candle to confirm
        confirm_bars = max(1, int(float(e.get("OI_CONFIRM_BARS") or 1)))
        max_idx = float(e.get("OI_MAX_INDEX_MOVE") or 0)              # e.g. 1.0: NIFTY already 1 % the trade's way → no
        pending = sent.setdefault("_confirm", {})
        kd_i: dict = {}

        def late_checks(name: str, side: str, ts) -> str | None:
            """OI_MAX_INDEX_MOVE / OI_OPT_TREND → why not to buy now, or None."""
            if max_idx:
                try:
                    if "kd" not in kd_i:
                        kd_i["kd"] = rules.KiteData(kite)
                    w = oi_optchart.index_moved(kd_i["kd"], today, naive, side, max_idx, rules.last_closed)
                    if w:
                        return "📉 " + w
                except Exception as ex:
                    logs.append(f"{name}: NIFTY move check n/a ({ex})")
            if opt_trend and ts:
                ok, txt = oi_optchart.trend_ok(opt_m5(ts), today)
                if not ok:
                    return "📊 " + txt
            return None
        peaks_cache: dict = {}

        def peaks_of(name: str) -> dict:
            """Today's highest OI per strike of one stock (for the exhaustion check)."""
            if name not in peaks_cache:
                fr = []
                for f in files:
                    try:
                        d = pd.read_csv(f, usecols=["name", "strike", "type", "oi"])
                        fr.append(d[d["name"] == name])
                    except Exception:
                        pass
                peaks_cache[name] = oi_entry.day_peaks(fr)
            return peaks_cache[name]

        def entry_blocked(name: str, side: str, strike) -> str | None:
            g = snap[snap["name"] == name]
            gp = prev_df[prev_df["name"] == name] if prev_df is not None else None
            if use_exhaust:
                w = oi_entry.exhausted(side, g, gp, peaks_of(name))
                if w:
                    return "⛽ " + w
            if use_prem and strike is not None:
                w = oi_entry.premium_inflated(side, float(strike), g, gp)
                if w:
                    return "💸 " + w
            return None

        def record(key: str, rec: dict, fill: dict, ts, ask) -> str:
            """Keep the trade for the exit manager; a live fill also gets its SL order. → extra push line."""
            if fill.get("fill"):
                trades[key] = {**rec, "ts": fill["ts"], "qty": fill["qty"], "entry": fill["fill"],
                               "exchange": fill.get("exchange", "NFO"), "gtt_id": fill.get("gtt_id"),
                               "roll": bool(fill.get("roll"))}
                if sl_pct:
                    oid, txt = place_sl(kite, fill["ts"], fill["qty"], fill["fill"], sl_pct, product,
                                        fill.get("exchange", "NFO"))
                    trades[key]["sl_oid"] = oid
                    return f"\n   {txt}"
            elif not auto:                                   # alerts only: follow it as a paper trade
                trades[key] = {**rec, "ts": ts, "qty": 0, "entry": ask, "paper": True}
            return ""

        # ── ARMED starts (OI_ENTRY=retest): buy the pullback to the broken level with a new floor, or cancel
        for key, arm in list(armed_s.items()):
            g = snap[snap["name"] == arm["name"]]
            gp = prev_df[prev_df["name"] == arm["name"]] if prev_df is not None else None
            if hm4 >= last_order:
                act, why = "cancel", f"{last_order[:2]}:{last_order[2:]} — no new orders"
            else:
                act, why = oi_entry.retest_step(arm, hm, g, gp)
            if act is None:
                continue
            armed_s.pop(key)
            icon = "🟢" if arm["side"] == "CE" else "🔴"
            if act == "cancel":
                pushes.append(f"{icon} {arm['name']} {arm['side']} — ❌ CANCELLED: {why}")
                continue
            r = atm_r(arm["name"], arm["side"])
            if r is None:
                continue
            k = r["option"]["strike"]
            blk = entry_blocked(arm["name"], arm["side"], k)
            if blk:
                pushes.append(f"{icon} {arm['name']} {arm['side']} — ❌ NO BUY at the retest: {blk}")
                continue
            row = g[(g["strike"] == k) & (g["type"] == arm["side"])]
            ts_now = row.iloc[0]["ts"] if len(row) else None
            ask = float(row.iloc[0]["ask"] or row.iloc[0]["ltp"] or 0) if len(row) else 0.0
            fill: dict = {}
            res_line = order(r, fill)
            rec = {"name": arm["name"], "side": arm["side"], "level": arm["level"], "stop": arm["stop"],
                   "entry_spot": float(g["spot"].iloc[0]), "opened": hm}
            extra = record(key, rec, fill, ts_now, ask)
            pushes.append(f"{icon} {arm['name']} {arm['side']} — ✅ RETEST BUY {k:g} {arm['side']} @ ₹{ask:g}: {why}\n"
                          f"   stop: stock back {'below' if arm['side'] == 'CE' else 'above'} {arm['stop']:g}\n"
                          f"   {arm.get('ctx', '')}\n   {res_line}{extra}")

        # ── waiting for the second candle (OI_CONFIRM=1): confirmed → buy, else cancel
        for key, p in list(pending.items()):
            icon = "🟢" if p["side"] == "CE" else "🔴"
            if hm4 >= last_order:
                act, why = "cancel", f"{last_order[:2]}:{last_order[2:]} — no new orders"
            else:
                act, why = oi_optchart.confirm_step(m5_of(p["name"]), opt_m5(p["ts"]), p["side"], p["level"],
                                                    at_hm(p["hm"]), confirm_bars)
            if act is None:
                continue
            pending.pop(key)
            if act == "cancel":
                pushes.append(f"{icon} {p['name']} {p['side']} — ❌ CANCELLED: {why}")
                continue
            r = atm_r(p["name"], p["side"])
            if r is None:
                continue
            k = r["option"]["strike"]
            g = snap[snap["name"] == p["name"]]
            row = g[(g["strike"] == k) & (g["type"] == p["side"])]
            ts_now = row.iloc[0]["ts"] if len(row) else None
            ask = float(row.iloc[0]["ask"] or row.iloc[0]["ltp"] or 0) if len(row) else 0.0
            blk = entry_blocked(p["name"], p["side"], k) or late_checks(p["name"], p["side"], ts_now)
            if blk:
                pushes.append(f"{icon} {p['name']} {p['side']} — confirmed, but ❌ no order: {blk}")
                continue
            fill: dict = {}
            res_line = order(r, fill)
            rec = {"name": p["name"], "side": p["side"], "level": p["level"], "stop": p["stop"],
                   "entry_spot": float(g["spot"].iloc[0]), "opened": hm}
            extra = record(key, rec, fill, ts_now, ask)
            pushes.append(f"{icon} {p['name']} {p['side']} — ✅ CONFIRMED BUY {k:g} {p['side']} @ ₹{ask:g}: {why}\n"
                          f"   stop: stock back {'below' if p['side'] == 'CE' else 'above'} {p['stop']:g}\n"
                          f"   {p.get('ctx', '')}\n   {res_line}{extra}")

        for s in found:
            key = f"{s['name']}|{s['signal']}"
            if key in started:
                continue
            started[key] = hm
            head = oi_start.line(s)
            if no_chase:
                why_s = ac.stretched(m5_of(s["name"]), s["signal"])
                if why_s:
                    logs.append(f"{head}\n   ⛔ STRETCHED — no order: {why_s}")
                    continue
            if hm4 >= last_order:
                logs.append(f"{head}\n   ⏰ {last_order[:2]}:{last_order[2:]} or later — no order")
                continue
            if order_from and hm4 < order_from:              # before OI_ORDER_FROM: alert only
                pushes.append(f"{head}\n   ⏱ before {order_from[:2]}:{order_from[2:]} — alert only, no order")
                continue
            if mk is None:
                try:
                    kd_m = rules.KiteData(kite)
                    mk = rules.market(today, naive, kd_m)
                    dt = rules.day_type(today, naive, kd_m) if against_write else None
                except Exception as ex:
                    mk, dt = (None, f"NIFTY n/a ({ex})"), ("flat", f"day type n/a ({ex})")
            if against_write:                                # day type: against the day / flat → writers needed
                ce = s["signal"] == "CE"
                need = dt[0] in (("down", "flat") if ce else ("up", "flat"))
                wrote = s.get("oi_puts" if ce else "oi_calls")
                if need and (wrote is None or wrote < against_write):
                    what = "puts written (a floor)" if ce else "calls written (a ceiling)"
                    logs.append(f"{head}\n   👀 WATCH — {dt[1]}: a {s['signal']} here needs {what} "
                                f"≥ {against_write:g}% in 10 min, now {wrote if wrote is not None else 'n/a'}% — no order")
                    continue
                ctx = dt[1] + (f" · {'puts' if ce else 'calls'} written {wrote:+.1f}% ✓" if need else " · with the day")
            elif (s["signal"] == "PE" and mk[0] == "up") or (s["signal"] == "CE" and mk[0] == "down"):
                logs.append(f"{head}\n   👀 WATCH — {mk[1]}: no {s['signal']} against the market")
                continue
            else:
                ctx = mk[1]
            if entry_mode == "retest":                       # don't buy the breakout — wait for the pullback
                armed_s[key] = {"name": s["name"], "side": s["signal"], "level": s["level"], "stop": s["stop"],
                                "hm": hm, "ctx": ctx}
                until = min(oi_entry.RETEST_UNTIL, last_order)
                pushes.append(f"{head}\n   {ctx}\n   ⏳ ARMED — buy only on a pullback to {s['level']:g} with a new "
                              f"floor there (within {oi_entry.RETEST_MIN} min, before {until[:2]}:{until[2:]})")
                continue
            blk = entry_blocked(s["name"], s["signal"], s["option"]["strike"])
            if blk:
                pushes.append(f"{head}\n   {ctx}\n   ❌ no order: {blk}")
                continue
            if confirm:                                      # buy only after the next 5-min candle confirms
                pending[key] = {"name": s["name"], "side": s["signal"], "level": s["level"], "stop": s["stop"],
                                "hm": hm, "ts": s["ts"], "ctx": ctx}
                pushes.append(f"{head}\n   {ctx}\n   ⏳ CONFIRM — buy only if the next 5-min candle also closes "
                              f"{'above' if s['signal'] == 'CE' else 'below'} {s['level']:g} with the option green")
                continue
            blk = late_checks(s["name"], s["signal"], s["ts"])
            if blk:
                pushes.append(f"{head}\n   {ctx}\n   ❌ no order: {blk}")
                continue
            fill: dict = {}
            res_line = order(s, fill)
            rec = {"name": s["name"], "side": s["signal"], "level": s["level"], "stop": s["stop"],
                   "entry_spot": s["spot"], "opened": hm}
            extra = record(key, rec, fill, s["ts"], s["entry"])
            pushes.append(f"{head}\n   {ctx}\n   {res_line}{extra}")
        print(f"  start trigger: {len(found)} start(s) this scan · 10-min base "
              f"{prev_p.name if prev_p else 'none'} · range from {len(window)} snapshot(s)")
    elif not use_rules:                                 # OI_NEW_RULES=0: buy every new signal (old way)
        for r in new:
            pushes.append(om.signal_line(r) + "\n   " + order(r))
            sent[r["name"]] = r["signal"]
    else:
        kd = rules.KiteData(kite, tokens=nse_tokens(kite, today),
                            futs={n: [{"instrument_token": t, "expiry": x} for t, x in u.get("futs", [])]
                                  for n, u in uni.items()})

        def evaluate(r: dict, prefix: str = "") -> None:
            name, side = r["name"], r["signal"]
            try:
                d = rules.decide(name, side, today, naive, float(r["spot"]), r["call_wall"], r["put_wall"],
                                 kd, r.get("fut"))
            except Exception as ex:                     # no rules read → no order (conservative)
                logs.append(f"{om.signal_line(r)}\n   ⚠️ rules failed ({ex}) — no order")
                return
            head = om.signal_line(r) + (f"\n   {prefix}" if prefix else "")
            if d["kind"] != "BUY":                      # no order now — don't let the line say BUY
                head = head.replace(" — BUY ", " — signal ", 1)
            if d["kind"] == "BUY":
                pushes.append(f"{head}\n   ✅ BUY — {d['text']}\n   {order(r)}")
            elif d["kind"] == "WAIT":
                z = d["level"]
                armed[name] = {"side": side, "lo": z.lo, "hi": z.hi, "label": z.label,
                               "since": naive.isoformat(), "checked": naive.isoformat()}
                pushes.append(f"{head}\n   ⏸ WAITING — {d['text']}")
            else:
                logs.append(f"{head}\n   👀 WATCH — {d['text']}")

        # 1. WAITING signals: break → buy, held / OI turned / 15:00 → cancel
        for name, w in list(armed.items()):
            side, z = w["side"], levels.Level(w["lo"], w["hi"], w["label"])
            r_now = by_name.get(name)
            score = r_now[f"{side.lower()}_score"] if r_now else None
            if hm4 >= rules.ORDER_UNTIL:
                pushes.append(f"❌ CANCELLED — {name} {side}: {z.text()} never broke by 15:00")
                armed.pop(name)
                continue
            if score is not None and score <= 2:
                pushes.append(f"❌ CANCELLED — {name} {side}: OI turned (score now {score}/6)")
                armed.pop(name)
                continue
            try:
                kind, txt, at = rules.watch_break(name, side, z, today,
                                                  datetime.datetime.fromisoformat(w["checked"]), naive, kd)
            except Exception as ex:
                logs.append(f"{name} {side} waiting: break check failed ({ex})")
                continue
            if kind == "BREAK":
                r = atm_r(name, side)
                pushes.append(f"{'🟢' if side == 'CE' else '🔴'} {name} {side} — ✅ BREAK → BUY: {txt}\n   "
                              + (order(r) if r else "no order — stock not in this scan"))
                armed.pop(name)
            elif kind == "HELD":
                pushes.append(f"❌ CANCELLED — {name} {side}: {txt}")
                armed.pop(name)
            else:
                w["checked"] = naive.isoformat()

        # 2. EARLY signals (before 09:40): decided at the first scan from 09:40 where still STRONG
        if hm4 >= rules.FIRST_ORDER:
            for name, side in list(early.items()):
                r_now = by_name.get(name)
                if hm4 >= rules.ORDER_UNTIL:
                    logs.append(f"⏱ EARLY — {name} {side} faded (not STRONG again by 15:00)")
                    early.pop(name)
                elif r_now and r_now.get("signal") == side:
                    early.pop(name)
                    evaluate(r_now, prefix=f"early signal → still STRONG at {now:%H:%M}")

        # 3. new signals
        for r in new:
            name, side = r["name"], r["signal"]
            sent[name] = side
            if name in armed and armed[name]["side"] != side:
                logs.append(f"{name}: waiting {armed.pop(name)['side']} dropped — signal flipped to {side}")
            early.pop(name, None) if early.get(name) != side else None
            if hm4 >= rules.ORDER_UNTIL:
                logs.append(f"{om.signal_line(r)}\n   ⏰ 15:00 or later — no order")
            elif hm4 < rules.FIRST_ORDER:
                early[name] = side
                logs.append(f"{om.signal_line(r)}\n   ⏱ EARLY — decided from 09:40 if still STRONG")
            else:
                evaluate(r)

    for m in pushes:
        print(m)
    for m in logs:
        print(m)
    if not a.dry_run:
        topic = e.get("OI_NTFY_TOPIC") or e.get("NTFY_TOPIC", "")
        out = pushes + (logs if push_all else [])
        if topic and out:
            push(topic, f"OI monitor {now:%H:%M}: {len(out)} update(s)", "\n\n".join(out))
        sent["_orders"] = n_orders
        state_p.write_text(json.dumps(sent))

    for d in DATA.iterdir():   # keep the last KEEP_DAYS days of snapshots
        if d.is_dir() and d.name < str(today - datetime.timedelta(days=KEEP_DAYS)):
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:          # output piped into head / less that closed early
        import os
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
