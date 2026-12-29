"""
Index OI-trend bot — NiftyTrader "Trending OI" style, every minute, ntfy alerts only. It NEVER places orders.

Every scan, per index (OITR_SYMBOLS, default NIFTY,SENSEX), on ATM ± OITR_STRIKES (5), OI added up over the
nearest OITR_EXPIRIES (2) expiries — on an expiry day the expiring one is dropped and the next 2 are used, since
its OI swings as positions close (one strike set for the day, re-centred only after a 5-strike move):
  CE chg / PE chg   Σ (OI now − OI at yesterday's close) of those calls / puts, in lots
  gap               PE chg − CE chg  (NiftyTrader "Diff in OI"); its 1-minute move = "Chg. in Dir."
  weighted gap      the same with near-ATM strikes counted fully, 2–3 strikes away 0.6, further 0.3
  day bias          (PE chg − CE chg) / (|PE| + |CE|): ≥ +20 % BULLISH, ≤ −20 % BEARISH
  COI PCR, PCR, Vol PCR, the ATM CE / PE premiums, the current-month future's price and OI
  OITR_LTP_CONFIRM=1 (off by default): OI is read together with each contract's price — OI ↑ LTP ↓ writing,
                   OI ↑ LTP ↑ long buildup, OI ↓ LTP ↑ short covering, OI ↓ LTP ↓ long unwinding (× OITR_LTP_UNWIND
                   0.5). CE chg / PE chg then mean bearish / bullish OI (call writing + put buying + put short
                   covering + call unwinding vs the mirror), counted from the first scan of the day, and every rule
                   above and below uses them. Switch it only before the market opens (the day's CSV mixes otherwise).

Alerts (09:30–15:00; expiry day of the watched expiry until 14:30):
  ⚡ JUMP (1 min)  weighted gap moves ≥ OITR_JUMP_X (3)× its normal minute move of the day, option volume that
                   minute ≥ OITR_JUMP_VOL (2)× the day's average, index the same way, and the premiums agree
                   (BUY CE: CE premium up and PE premium down; BUY PE the mirror).
  📊 FLOW (15 min) puts added − calls added ≥ OITR_MIN_FLOW (0.5) % of the strikes' OI, ≥ OITR_RATIO (2)× the
                   other side (or that side falling), index the same way, premiums agree over the window.
  Each alert says:
   - what kind of move: PUT WRITING (floor, holdable) / CALL SHORT COVERING (fast, book quickly) — or the PE mirror
   - where it happened: the strike with the biggest change that minute and how far from ATM
   - futures: LONG BUILDUP / SHORT COVERING / SHORT BUILDUP / LONG UNWINDING over the last 5 min
   - tag: STRONG (15-min flow + day agree) / EARLY / AGAINST DAY; ⭐ BOTH INDEXES when NIFTY and SENSEX jump
     the same way in the same minute
   - option + premium, stop (index level and premium), target (the biggest OI wall), a suggestion
  OITR_BOOK_PCT / OITR_LOCK_PCT / OITR_LOCK_TRAIL (8): premium profit lock (0 = off) — half booked at +BOOK %, after
                   +LOCK % the rest exits TRAIL % under its peak (never under the entry); the Kite stop follows.
  OITR_FAST_SEC    > 0: while a real trade is open its premium is checked every that many seconds for −25 %, +BOOK %
                   and the lock (0 = off, once a minute). Index stops and OI exits stay on the minute scan.
  OITR_TURN_LOTS   > 0: 🔀 TURN test entry with that many lots — NEUTRAL day, the index ran ≥ 0.2 % in 20 min to a
                   low / high and turns back (0 = off). Not proven: 13 replay trades on liquid days.
  OITR_EARLY_LOTS  > 0: EARLY signals buy at most that many lots (0 = OITR_LOTS).
  OITR_SKIP_TAGS   tags not alerted / traded at all, e.g. EARLY (off by default). Live 23–28 Dec: EARLY 35 trades 26 %
                   won. Replays are only valid on days the contracts really traded (check volume per minute).
  Skipped: index within 0.15 % of the opposite OI wall (no room), premiums not agreeing.
  While an alert is open, the same side does not alert again; the opposite side closes it (reversal).

Exits — OITR_LOTS (2) lots per alert, on a ladder of index levels: previous-day pivots P / R1–R3 / S1–S3, CPR
  (BC / TC), previous-day high / low (PDH / PDL), the 5-min Supertrend(10,3), today's OI walls and yesterday's
  closing-OI walls (PD CE wall / PD PE wall: strike-wise PCR extremes) (levels within 0.04 % merged):
  stop      the nearest level behind the entry − OITR_LEVEL_BUF (0.05 %), at least OITR_STOP_PCT (0.1 %) away
  💰 LOT 1  booked when the index reaches the first level ahead (≥ OITR_T1_MIN 0.1 % away; "near" = within 0.02 %)
  lot 2     rides level by level: each level reached becomes its stop (📈 push); back through it by the buffer
            = reversal → 🚪 EXIT; no level left → rides to 15:15
  emergency (all lots): 🚪 day bias turned away (2 scans, same strike set) · 🚪 opposite ⚡ OI jump ·
            ❌ premium −25% · ⏰ 15:15. No opposite alert while a trade is open.
  OI against: the 15-min flow points the other way on OITR_AGAINST_SCANS (3) fresh OI updates in a row, the
            index moves against the trade and the premium is below where that run started → ✂️ HALF: book half
            and pull the stop to the nearest level (or the entry, in profit) behind the price; after lot 1 / a
            second time → 🚪 EXIT the rest. OITR_AGAINST_SCANS=0 turns it off.
  fresh 5-min flow: only the newest OI (day totals now vs OITR_FRESH_MIN 5 min ago): the side against the trade
            added ≥ OITR_FRESH_PCT (0.25) % of the OI more than the trade's side, ≥ OITR_FRESH_RATIO (1.5) × it,
            the ATM premium of the trade's side fell ≥ OITR_FRESH_DROP (8) %, the index moved against the trade,
            all on OITR_FRESH_CONFIRM (2) fresh OI updates in a row → the same ✂️ HALF / 🚪 EXIT. OITR_FRESH_MIN=0 = off.
  🔁 re-entry: after an exit in profit (not a stop, not 15:15) the bot waits — no time limit, only the data — for
            the index to go back through the level that ended the ride, with the day bias still the same way,
            the 15-min flow not against, the fresh 5-min OI not against and the premium rising; then it buys
            again (new ATM, lots by funds × OITR_REENTRY_SIZE (1), no cooldown). At most OITR_REENTRY_MAX (2) per
            trend; a stop or any other new trade ends the trend. OITR_REENTRY=0 turns it off.
  Kite safety stop: −30 % at entry; after lot 1 and each level passed it trails to OITR_TRAIL_SL (8) % under
            the premium there, not below the buy price, always under the current price.
Orders (OITR_AUTO_TRADE=1 in .env; off by default — alerts only):
  each BUY alert buys as many lots as the funds cover, up to OITR_LOTS (2), of the alert's option, LIMIT just above the ask (cancelled if not
  filled in 8 s), product OITR_PRODUCT (MIS); a stop-loss SELL in Kite OITR_SAFETY_SL (30) % below the fill is
  a safety net if the bot stops. Every exit push sells its lots (lot 1 / the rest), never more than the open
  position; an unfilled sell is retried next minute. OITR_TRADE_NAMES (NIFTY,SENSEX), OITR_MAX_ORDERS (20/day).
  The result line ("order ✓ …" / "order ✗ …") is added to the push.
Day report at 16:00 (push): every alert — entry, exit, time held, index move, option result, ₹ for 1 lot,
  totals by tag — plus scorecard.csv. Manual: --report [YYYY-MM-DD].

Settings (.env, all optional): OITR_TOPIC (oi-change-alert-index), OITR_SYMBOLS, OITR_STRIKES, OITR_WINDOW (15),
  OITR_MIN_FLOW, OITR_RATIO, OITR_COOLDOWN (45), OITR_JUMP_X, OITR_JUMP_VOL, OITR_JUMP_COOLDOWN (10),
  OITR_EXPIRIES (2), OITR_SUMMARY_MIN (60), OITR_STOP_PCT (0.1, the stop's minimum distance), OITR_FROM (0930), OITR_UNTIL (1500), OITR_EXPIRY_UNTIL (1430), OITR_WALL_PCT (0.15)
Data: data/oitrend/<date>/<SYM>.csv (one row a scan), base.json, state.json, scorecard.csv.

Cron:  * * * * 1-5 cd /root/stockAnalyser && /root/venv/bin/python scripts/oi_trend_bot.py >> oi_trend.log 2>&1
Manual: --force --dry-run (scan now, print only) · --test-push · --replay YYYY-MM-DD · --scorecard
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import pathlib
import time

import requests
from kiteconnect import KiteConnect

ROOT = pathlib.Path(__file__).parent.parent
DATA = ROOT / "data" / "oitrend"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
RUN_FROM, RUN_TO = datetime.time(9, 16), datetime.time(15, 25)
INDEX = {  # name: (exchange of options, spot key, spot token)
    "NIFTY": ("NFO", "NSE:NIFTY 50", 256265),
    "BANKNIFTY": ("NFO", "NSE:NIFTY BANK", 260105),
    "SENSEX": ("BFO", "BSE:SENSEX", 265),
}
FIELDS = ["time", "spot", "ce_chg", "pe_chg", "ce_oi", "pe_oi", "ce_vol", "pe_vol", "wgap", "ce_prem", "pe_prem",
          "fut", "fut_oi", "atm", "expiry"]
EXIT_AT = "15:15"


# ───────────────────────── helpers ─────────────────────────

def env() -> dict:
    e = {}
    for p in (ROOT / ".env",):
        if p.exists():
            for line in p.read_text().splitlines():
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    e[k.strip()] = v.strip().strip('"').strip("'")
    return e


def cfg(e: dict, key: str, default: float) -> float:
    try:
        return float(e.get(key) or default)
    except ValueError:
        return float(default)


def push(topic: str, title: str, body: str, prio: str = "high") -> bool:
    """→ True when ntfy took it. A refused push is logged (429 = the free 250 messages a day are used up)."""
    try:
        r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode(),
                          headers={"Title": title.encode(), "Priority": prio, "Tags": "bar_chart"}, timeout=10)
        if r.ok:
            return True
        print(f"⚠️ PUSH NOT DELIVERED ({r.status_code}): {title}")
    except Exception as ex:
        print(f"⚠️ PUSH NOT DELIVERED ({ex!r}): {title}")
    return False


def kite_read(fn, what: str, waits: tuple = (1.0, 2.5)):
    """A read-only Kite call, tried again after each wait: "Too many requests" clears within a second or two.
    Never for placing orders. Raises the last error."""
    for w in (*waits, None):
        try:
            return fn()
        except Exception as ex:
            if w is None:
                raise
            print(f"{what}: {ex!r} — trying again in {w:g} s")
            time.sleep(w)


def lakh(lots: float) -> str:
    return f"{lots / 1e5:+.2f} L" if abs(lots) >= 1e5 else f"{lots:+,.0f}"


def mins(a: str, b: str) -> int:
    """Minutes from HH:MM a to HH:MM b."""
    return int((datetime.datetime.strptime(b, "%H:%M") - datetime.datetime.strptime(a, "%H:%M")).total_seconds() // 60)


def names_of(e: dict) -> list[str]:
    return [x.strip().upper() for x in (e.get("OITR_SYMBOLS") or "NIFTY,SENSEX").split(",")
            if x.strip().upper() in INDEX]


def kite_of(e: dict) -> KiteConnect:
    k = KiteConnect(e.get("KITE_API_KEY", ""))
    k.set_access_token(e.get("KITE_ACCESS_TOKEN", ""))
    return k


def instruments(kite: KiteConnect, today: datetime.date, names: list[str]) -> dict:
    """{name: {expiry: [legs]}, "_fut": {name: {ts, token, ex}}} — the next 2 option expiries and the nearest
    future, cached for the day."""
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / f"instr_{today}.json"
    if p.exists():
        d = json.loads(p.read_text())
        if all(n in d for n in names) and d.get("_v") == 2:
            return d
    out: dict = {"_fut": {}, "_v": 2}
    futs: dict = {}
    for ex in sorted({INDEX[n][0] for n in names}):
        for r in kite.instruments(ex):
            n = r["name"]
            if n not in names or r["expiry"] < today:
                continue
            if r["instrument_type"] in ("CE", "PE"):
                out.setdefault(n, {}).setdefault(str(r["expiry"]), []).append(
                    {"strike": float(r["strike"]), "type": r["instrument_type"], "ts": r["tradingsymbol"],
                     "token": int(r["instrument_token"]), "lot": int(r["lot_size"] or 1)})
            elif r["instrument_type"] == "FUT":
                futs.setdefault(n, []).append((r["expiry"], r["tradingsymbol"], int(r["instrument_token"]), ex))
    for n in names:
        if n in out:
            keep = sorted(out[n])[:3]
            out[n] = {x: out[n][x] for x in keep}
        if futs.get(n):
            _, ts, tok, ex = min(futs[n])
            out["_fut"][n] = {"ts": ts, "token": tok, "ex": ex}
    p.write_text(json.dumps(out))
    for old in DATA.glob("instr_*.json"):
        if old != p:
            old.unlink()
    return out


def prev_oi(kite: KiteConnect, token: int, day: datetime.date) -> float:
    rows = kite.historical_data(token, datetime.datetime.combine(day - datetime.timedelta(days=10), datetime.time(9, 15)),
                                datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time(15, 30)),
                                "day", oi=True)
    return float(rows[-1]["oi"]) if rows else 0.0


def use_expiries(exps: list[str], day_s: str, e: dict) -> list[str]:
    """Expiries whose OI is added up: the nearest OITR_EXPIRIES (2); on an expiry day the expiring one is dropped
    (its OI swings as positions close) and the next ones are used."""
    n = int(cfg(e, "OITR_EXPIRIES", 2))
    exps = [x for x in sorted(exps) if x >= day_s]
    if exps and exps[0] == day_s:
        exps = exps[1:]
    return exps[:n]


def buy_expiry(exps: list[str], day: datetime.date) -> str:
    """The option to buy: the nearest expiry at least 2 days away (a 0–1 day option loses its premium to time
    decay even when the index is flat)."""
    for x in sorted(exps):
        if (datetime.date.fromisoformat(x) - day).days >= 2:
            return x
    return sorted(exps)[-1]


def add_leg(per: dict, base: dict, key: tuple, oi: float, vol: float, ltp: float, b: float, first: bool) -> None:
    """Add one contract into the per-strike totals (OI and volume summed over expiries; premium from the
    nearest expiry used)."""
    if key not in per:
        per[key] = {"oi": 0.0, "vol": 0.0, "ltp": 0.0}
        base[key] = 0.0
    per[key]["oi"] += oi
    per[key]["vol"] += vol
    base[key] += b
    if first:
        per[key]["ltp"] = ltp


def weight(k: float, center: float, step: float) -> float:
    d = abs(k - center) / step if step else 0
    return 1.0 if d <= 1 else 0.6 if d <= 3 else 0.3


def build_row(hm: str, spot: float, per: dict, base: dict, center: float, step: float, expiry: str,
              fut: float, fut_oi: float, acc: dict | None = None) -> dict:
    """per: {(strike, type): {oi, vol, ltp}} in lots; base: {(strike, type): yesterday's OI in lots}.
    acc (OITR_LTP_CONFIRM=1): the day's OI+LTP totals → CE chg = bearish OI, PE chg = bullish OI, weighted gap
    from them; the raw sums are kept as ce_raw / pe_raw."""
    a = {"CE": [0.0, 0.0, 0.0, 0.0], "PE": [0.0, 0.0, 0.0, 0.0]}   # chg, oi, vol, weighted chg
    for (k, t), v in per.items():
        if (k, t) not in base:
            continue
        c = v["oi"] - base[(k, t)]
        x = a[t]
        x[0] += c
        x[1] += v["oi"]
        x[2] += v["vol"]
        x[3] += c * weight(k, center, step)
    return {"time": hm, "spot": spot, "ce_chg": a["CE"][0], "pe_chg": a["PE"][0], "ce_oi": a["CE"][1],
            "pe_oi": a["PE"][1], "ce_vol": a["CE"][2], "pe_vol": a["PE"][2], "wgap": a["PE"][3] - a["CE"][3],
            "ce_prem": per.get((center, "CE"), {}).get("ltp", 0.0), "pe_prem": per.get((center, "PE"), {}).get("ltp", 0.0),
            "fut": fut, "fut_oi": fut_oi, "atm": center, "expiry": expiry} | (
        {} if acc is None else {"ce_raw": a["CE"][0], "pe_raw": a["PE"][0], "ce_chg": acc.get("bear", 0.0),
                                "pe_chg": acc.get("bull", 0.0), "wgap": acc.get("wbull", 0.0) - acc.get("wbear", 0.0),
                                "ltp": dict(acc)})


CATS = ("cw", "cb", "csc", "clu", "pw", "pb", "psc", "pu")
CAT_NAME = {"cw": "call writing", "cb": "call buying", "csc": "call short covering", "clu": "call long unwinding",
            "pw": "put writing", "pb": "put buying", "psc": "put short covering", "pu": "put long unwinding"}
BEAR_CATS, BULL_CATS = ("cw", "pb", "psc", "clu"), ("pw", "cb", "csc", "pu")


def ltp_classify(per: dict, ref: dict, acc: dict, center: float, step: float, unwind: float) -> None:
    """OI read together with the option's price (LTP), contract by contract:
         OI ↑ LTP ↓  writing        (CE: call writing → bearish · PE: put writing → bullish)
         OI ↑ LTP ↑  long buildup   (CE: call buying  → bullish · PE: put buying  → bearish)
         OI ↓ LTP ↑  short covering (CE → bullish, fast up · PE → bearish, fast down)
         OI ↓ LTP ↓  long unwinding (CE → bearish · PE → bullish), counted × unwind (no fresh sellers)
       LTP is compared with the price at the contract's previous OI change (SENSEX OI updates every few minutes).
       Flat LTP: OI added counts as writing, OI cut is ignored. Updates ref {key: [oi, ltp]} and the day totals acc
       (lots, per category, plus bear / bull and their near-ATM weighted versions)."""
    for key, v in per.items():
        oi, ltp = v["oi"], v["ltp"]
        r = ref.get(key)
        if r is None or not ltp:
            ref[key] = [oi, ltp]
            continue
        d_oi, d_p = oi - r[0], ltp - r[1]
        if abs(d_oi) < 1e-9:
            continue
        ref[key] = [oi, ltp]
        t = key[1]
        if d_oi > 0:
            cat = ("cw" if t == "CE" else "pw") if d_p <= 0 else ("cb" if t == "CE" else "pb")
            amt = d_oi
        elif d_p > 0:
            cat, amt = ("csc" if t == "CE" else "psc"), -d_oi
        elif d_p < 0:
            cat, amt = ("clu" if t == "CE" else "pu"), -d_oi * unwind
        else:
            continue
        acc[cat] = acc.get(cat, 0.0) + amt
        w = weight(key[0], center, step)
        side = "bear" if cat in BEAR_CATS else "bull"
        acc[side] = acc.get(side, 0.0) + amt
        acc["w" + side] = acc.get("w" + side, 0.0) + amt * w


def ltp_text(acc: dict) -> str:
    """The biggest OI+LTP categories of the day, e.g. 'call writing +1.2 L · put buying +40,000'."""
    top = sorted(((acc.get(c, 0.0), c) for c in CATS if acc.get(c, 0.0) > 0), reverse=True)[:3]
    return " · ".join(f"{CAT_NAME[c]} {lakh(v)}" for v, c in top) or "no OI change yet"


def ltp_move(side: str, acc: dict) -> str:
    """The main OI+LTP driver of the day on the trade's side."""
    cs = BULL_CATS[:3] if side == "CE" else BEAR_CATS[:3]
    v, c = max((acc.get(c, 0.0), c) for c in cs)
    return CAT_NAME[c].upper() if v > 0 else ("PUT WRITING" if side == "CE" else "CALL WRITING")


def bias(ce: float, pe: float) -> tuple[str, float]:
    tot = abs(ce) + abs(pe)
    d = (pe - ce) / tot * 100 if tot else 0.0
    return ("BULLISH" if d >= 20 else "BEARISH" if d <= -20 else "NEUTRAL"), d


def coi_pcr(ce: float, pe: float) -> str:
    return f"{pe / ce:.2f}" if ce > 0 else ("∞" if pe > 0 else "n/a")


def walls(per: dict, spot: float) -> tuple[float | None, float | None]:
    """Resistance = strike ≥ spot with the most CE OI; support = strike ≤ spot with the most PE OI."""
    ce = [(v["oi"], k) for (k, t), v in per.items() if t == "CE" and k >= spot]
    pe = [(v["oi"], k) for (k, t), v in per.items() if t == "PE" and k <= spot]
    return (max(ce)[1] if ce else None), (max(pe)[1] if pe else None)


def prev_walls(base: dict, spot: float) -> list:
    """Yesterday's closing OI as levels: the strike above the price with the most call OI (resistance, the
    low strike-PCR side) and the one below with the most put OI (support, the high strike-PCR side)."""
    ce = [(v, k) for (k, t), v in base.items() if t == "CE" and k >= spot and v > 0]
    pe = [(v, k) for (k, t), v in base.items() if t == "PE" and k <= spot and v > 0]
    return ([(max(ce)[1], "PD CE wall")] if ce else []) + ([(max(pe)[1], "PD PE wall")] if pe else [])


# ───────────────────────── analysis ─────────────────────────

def same_set(rows: list[dict]) -> list[dict]:
    now = rows[-1]
    return [r for r in rows if r["atm"] == now["atm"] and r["expiry"] == now["expiry"]]


def fresh(rows: list[dict]) -> list[dict]:
    """Only the scans where the exchange's OI actually changed (BSE publishes SENSEX OI only every few minutes;
    the minutes in between repeat the same OI and would make every update look like a jump)."""
    out = []
    for r in rows:
        if not out or (r["ce_chg"], r["pe_chg"]) != (out[-1]["ce_chg"], out[-1]["pe_chg"]):
            out.append(r)
    return out


def jump(rows: list[dict], e: dict) -> dict | None:
    allm = same_set(rows)
    if len(allm) < 12:
        return None
    same = fresh(allm)
    now, prev = allm[-1], same[-2] if len(same) >= 2 else None
    if prev is None or same[-1] is not now or mins(prev["time"], now["time"]) > 5:
        return None                                         # no fresh OI this minute
    hist = same[2:-1]                                       # skip the opening updates' noise
    moves = [abs(b["wgap"] - a["wgap"]) for a, b in zip(hist, hist[1:])]
    vols = [(b["ce_vol"] + b["pe_vol"]) - (a["ce_vol"] + a["pe_vol"]) for a, b in zip(hist, hist[1:])]
    if len(moves) < 6:
        return None
    norm, vavg = sum(moves) / len(moves), sum(vols) / len(vols)
    dg = now["wgap"] - prev["wgap"]
    dv = (now["ce_vol"] + now["pe_vol"]) - (prev["ce_vol"] + prev["pe_vol"])
    j = {"dg": dg, "x": abs(dg) / norm if norm else 0.0, "vx": dv / vavg if vavg > 0 else 0.0,
         "ds": now["spot"] - prev["spot"], "dce": now["ce_chg"] - prev["ce_chg"],
         "dpe": now["pe_chg"] - prev["pe_chg"], "dcp": now["ce_prem"] - prev["ce_prem"],
         "dpp": now["pe_prem"] - prev["pe_prem"], "signal": None, "blocked": ""}
    j["big"] = j["x"] >= cfg(e, "OITR_JUMP_X", 3) and j["vx"] >= cfg(e, "OITR_JUMP_VOL", 2)
    j["dir"] = "CE" if dg > 0 else "PE"
    if j["big"]:
        side = j["dir"]
        if (side == "CE") != (j["ds"] > 0) or j["ds"] == 0:
            j["blocked"] = "index not following"
        elif not (j["dcp"] > 0 if side == "CE" else j["dpp"] > 0):
            j["blocked"] = "option premium not rising"
        else:
            j["signal"] = side
        recent = [r["spot"] for r in allm[-4:]]
        j["swing"] = min(recent) if side == "CE" else max(recent)
    return j


def prem_ok(side: str, dcp: float, dpp: float) -> bool:
    return (dcp > 0 and dpp < 0) if side == "CE" else (dpp > 0 and dcp < 0)


def flow(rows: list[dict], e: dict) -> dict:
    now = rows[-1]
    win = int(cfg(e, "OITR_WINDOW", 15))
    b, dpct = bias(now["ce_chg"], now["pe_chg"])
    out = {"bias": b, "diff_pct": dpct, "signal": None, "win": win, "blocked": ""}
    past = None
    for r in same_set(rows)[:-1]:
        if mins(r["time"], now["time"]) >= win:
            past = r
    if past is None:
        return out
    d_ce, d_pe, d_s = now["ce_chg"] - past["ce_chg"], now["pe_chg"] - past["pe_chg"], now["spot"] - past["spot"]
    min_flow = (now["ce_oi"] + now["pe_oi"]) * cfg(e, "OITR_MIN_FLOW", 0.5) / 100
    ratio = cfg(e, "OITR_RATIO", 2)
    out.update(d_ce=d_ce, d_pe=d_pe, d_spot=d_s)
    bull = d_pe - d_ce >= min_flow and (d_ce <= 0 or d_pe >= ratio * d_ce)
    bear = d_ce - d_pe >= min_flow and (d_pe <= 0 or d_ce >= ratio * d_pe)
    side = "CE" if bull else "PE" if bear else None
    out["dir"] = side
    if side:
        if (side == "CE") != (d_s > 0) or abs(d_s) < now["spot"] * 0.0003:
            out["blocked"] = "index not following"
        elif not prem_ok(side, now["ce_prem"] - past["ce_prem"], now["pe_prem"] - past["pe_prem"]):
            out["blocked"] = "premiums not agreeing"
        else:
            out["signal"] = side
            window = [r["spot"] for r in rows if r["time"] >= past["time"]]
            out["swing"] = min(window) if side == "CE" else max(window)
    return out


def sharp_turn(rows: list[dict], bias_: str) -> tuple[str, float, float] | None:
    """Neutral day only: the index ran ≥ 0.2 % to a 20-min low / high within the last 6 min and now turns back 0.06–
    0.15 % with the last closes agreeing → (side, the turning point, the size of the run)."""
    s = [r["spot"] for r in rows[-21:]]
    if bias_ != "NEUTRAL" or len(s) < 21:
        return None
    x = s[-1]
    for side, g in (("CE", 1), ("PE", -1)):
        ext = min(s) if g > 0 else max(s)
        if ext in s[-7:] and 0.06 <= g * (x - ext) / x * 100 <= 0.15 and g * (s[0] - ext) / x * 100 >= 0.2 \
                and g * (x - s[-2]) > 0 and g * (s[-2] - s[-3]) >= 0:
            return side, ext, s[0] - ext
    return None


def fresh5(rows: list[dict], e: dict) -> tuple[dict | None, float, float]:
    """The newest OI: day totals now vs OITR_FRESH_MIN (5) min ago on the same strike set → (past row, Δcalls, Δputs)."""
    now, fmin = rows[-1], cfg(e, "OITR_FRESH_MIN", 5) or 5
    past = None
    for r in same_set(rows)[:-1]:
        if mins(r["time"], now["time"]) >= fmin:
            past = r
    if past is None or mins(past["time"], now["time"]) > fmin + 3:
        return None, 0.0, 0.0
    return past, now["ce_chg"] - past["ce_chg"], now["pe_chg"] - past["pe_chg"]


def bias_turned(rows: list[dict], side: str, tr: dict) -> bool:
    """Exit when the day bias moves away from the trade for 2 scans in a row on the same strike set (a strike
    re-centre is not a market change). A trade entered with the bias (BULLISH for CE) exits when it is no longer
    that; a NEUTRAL-entry trade exits when the bias turns fully against it; an AGAINST DAY trade (bias already
    against at entry) is left to its levels."""
    same = same_set(rows)
    if len(same) < 3 or any(rows[-i] is not same[-i] for i in (1, 2, 3)):
        return False                                       # needs 3 scans on the current strike set
    want = "BULLISH" if side == "CE" else "BEARISH"
    opposite = "BEARISH" if side == "CE" else "BULLISH"
    last2 = [bias(r["ce_chg"], r["pe_chg"])[0] for r in same[-2:]]
    entry = tr.get("bias", want if tr.get("tag") == "STRONG" else "")
    if entry == want:
        return all(b != want for b in last2)
    if entry == opposite:
        return False                                       # entered against the day: the bias has not changed
    return all(b == opposite for b in last2)


def pivots(h: float, l: float, c: float) -> list:
    """Classic floor pivots + CPR from the previous day's high / low / close (as on Kite charts)."""
    p = (h + l + c) / 3
    bc = (h + l) / 2
    tc = 2 * p - bc
    bc, tc = min(bc, tc), max(bc, tc)
    r = h - l
    return [(p, "P"), (bc, "BC"), (tc, "TC"), (2 * p - l, "R1"), (p + r, "R2"), (h + 2 * (p - l), "R3"),
            (2 * p - h, "S1"), (p - r, "S2"), (l - 2 * (h - p), "S3")]


def supertrend(bars: list, n: int = 10, mult: float = 3.0) -> float | None:
    """Supertrend of (high, low, close) bars; the value on the last bar."""
    if len(bars) < n + 2:
        return None
    atr, fu, fl, st_, pc = None, None, None, None, None
    for i, (h, l, c) in enumerate(bars):
        tr = h - l if pc is None else max(h - l, abs(h - pc), abs(l - pc))
        atr = tr if atr is None else (atr * (n - 1) + tr) / n
        mid = (h + l) / 2
        ub, lb = mid + mult * atr, mid - mult * atr
        if fu is None:
            fu, fl, st_ = ub, lb, ub
        else:
            nfu = ub if (ub < fu or pc > fu) else fu
            nfl = lb if (lb > fl or pc < fl) else fl
            if st_ == fu:
                st_ = nfu if c <= nfu else nfl
            else:
                st_ = nfl if c >= nfl else nfu
            fu, fl = nfu, nfl
        pc = c
    return st_


def ladder(levels: list, spot: float) -> list:
    """Sorted support / resistance levels; ones closer than 0.04 % merged into one (names joined)."""
    out: list = []
    for x, nm in sorted((float(x), nm) for x, nm in levels if x):
        if out and x - out[-1][0] < spot * 0.0004:
            out[-1] = ((out[-1][0] + x) / 2, out[-1][1] + "/" + nm)
        else:
            out.append((x, nm))
    return out


def index_levels(kite, name: str, day: datetime.date, upto: datetime.datetime | None, cache: dict) -> list:
    """Pivots + CPR + previous-day high / low (PDH / PDL) and the 5-min Supertrend(10,3), closed candles only."""
    tok = INDEX[name][2]
    if "piv" not in cache:
        d = kite.historical_data(tok, datetime.datetime.combine(day - datetime.timedelta(days=10), datetime.time(9, 15)),
                                 datetime.datetime.combine(day - datetime.timedelta(days=1), datetime.time(15, 30)), "day")
        cache["piv"] = (pivots(d[-1]["high"], d[-1]["low"], d[-1]["close"])
                        + [(d[-1]["high"], "PDH"), (d[-1]["low"], "PDL")]) if d else []
    out = list(cache["piv"])
    if "m5" not in cache or upto is None:
        cache["m5"] = kite.historical_data(tok, datetime.datetime.combine(day - datetime.timedelta(days=6),
                                                                          datetime.time(9, 15)),
                                           datetime.datetime.combine(day, datetime.time(15, 30)), "5minute")
    end = upto or datetime.datetime.now(IST).replace(tzinfo=None)
    bars = [(c["high"], c["low"], c["close"]) for c in cache["m5"]
            if c["date"].replace(tzinfo=None) + datetime.timedelta(minutes=5) <= end]
    v = supertrend(bars)
    if v:
        out.append((v, "ST5"))
    return out


def flow_text(f: dict) -> str:
    if "d_ce" not in f:
        return "15-min flow: building history"
    return f"last {f['win']} min: calls {lakh(f['d_ce'])} · puts {lakh(f['d_pe'])} lots · index {f['d_spot']:+.1f}"


def jump_text(j: dict) -> str:
    return (f"1-min jump: gap {lakh(j['dg'])} lots ({j['x']:.1f}× normal) · calls {lakh(j['dce'])} · "
            f"puts {lakh(j['dpe'])} · volume {j['vx']:.1f}× avg · index {j['ds']:+.1f}")


def move_type(side: str, dce: float, dpe: float) -> str:
    """Which side drove the move."""
    if side == "CE":
        return "PUT WRITING" if dpe >= -dce else "CALL SHORT COVERING"
    return "CALL WRITING" if dce >= -dpe else "PUT UNWINDING"


def futures_state(rows: list[dict]) -> str:
    same = [r for r in rows if r.get("fut")]
    if len(same) < 2:
        return ""
    now = same[-1]
    past = next((r for r in reversed(same[:-1]) if mins(r["time"], now["time"]) >= 5), same[0])
    dp, doi = now["fut"] - past["fut"], now["fut_oi"] - past["fut_oi"]
    if abs(doi) < now["fut_oi"] * 0.0005:
        return f"futures {dp:+.1f}, OI flat"
    if dp >= 0:
        return "futures LONG BUILDUP" if doi > 0 else "futures SHORT COVERING"
    return "futures SHORT BUILDUP" if doi > 0 else "futures LONG UNWINDING"


def where(per: dict, prev_per: dict, side: str, center: float, step: float, spot: float) -> tuple[str, float]:
    """The strike with the biggest change this minute on the side that drove the move; returns text, distance."""
    t = "PE" if side == "CE" else "CE"                     # CE alert is driven by puts (written) or calls (covered)
    best = None
    for (k, tt), v in per.items():
        if (k, tt) in prev_per:
            c = v["oi"] - prev_per[(k, tt)]
            score = c if tt == t else -c
            if best is None or score > best[0]:
                best = (score, k, tt, c)
    if not best:
        return "", 0.0
    _, k, tt, c = best
    atm = min((kk for kk, _ in per), key=lambda x: abs(x - spot))
    d = abs(k - atm) / step if step else 0
    pos = "ATM" if d < 1 else f"{d:.0f} strike{'s' if d >= 2 else ''} {'above' if k > atm else 'below'}"
    return f"at {k:g} {tt} ({lakh(c)} lots, {pos})", d


def suggest(side: str, kind: str, mtype: str, fut: str, tag: str, dist: float) -> str:
    tips = []
    tips.append({"STRONG": "flow and day agree — normal size",
                 "EARLY": "15-min flow not confirmed yet — half size, add if the gap keeps moving",
                 "AGAINST DAY": "against the day's writing — small size, book fast",
                 "TURN": "test entry against the last move — small size, book fast"}.get(tag, ""))
    if "BUYING" in mtype:
        tips.append("option buyers chasing — momentum, trail the stop")
    elif "WRITING" in mtype:
        tips.append("writers building a " + ("floor" if side == "CE" else "ceiling") + " — can hold for the target")
    else:
        tips.append("short covering / unwinding — fast move, book 20–25% quickly")
    want_long = side == "CE"
    if fut:
        if ("LONG BUILDUP" in fut or "SHORT COVERING" in fut) == want_long and "flat" not in fut:
            tips.append("futures agree")
        elif "flat" not in fut:
            tips.append("futures disagree — smaller size")
    if dist >= 3:
        tips.append("the change is far from ATM — weaker")
    return " · ".join(t for t in tips if t)


# ───────────────────────── engine (shared by live and replay) ─────────────────────────

class Engine:
    """One minute of one index → events (alerts / exits). State lives in `st` (saved between runs)."""

    def __init__(self, name: str, e: dict, st: dict, log: list, step: float, is_expiry_day: bool, lot: int = 1):
        self.name, self.e, self.st, self.log, self.step, self.expiry_day = name, e, st, log, step, is_expiry_day
        self.lot = lot
        st.setdefault("open", {})

    def window_ok(self, hm: str) -> str:
        frm = (self.e.get("OITR_FROM") or "0930").replace(":", "")
        until = (self.e.get("OITR_EXPIRY_UNTIL") or "1430") if self.expiry_day else (self.e.get("OITR_UNTIL") or "1500")
        h = hm.replace(":", "")
        if h < frm:
            return "before " + frm
        if h > until.replace(":", ""):
            return ("expiry day after " if self.expiry_day else "after ") + until
        return ""

    def close(self, side: str, tr: dict, hm: str, spot: float, p_now: float, lots: int, icon: str, why: str,
              events: list) -> None:
        """Book `lots` of an open trade; when none are left the trade is closed and logged."""
        p_now = round(p_now or 0.0, 2)
        tr.setdefault("parts", []).append({"time": hm, "prem": p_now, "lots": lots, "why": icon, "spot": spot})
        tr["lots"] -= lots
        pnl = (p_now / tr["prem"] - 1) * 100 if tr["prem"] and p_now else 0.0
        left = tr["lots"]
        title = f"{icon} {self.name} {side} — {pnl:+.0f}%" + (f" · {lots} of {tr['lots0']} lots" if left else "")
        lines = [f"{icon} {side} — {self.name} {tr['opt']} · exit {lots} lot{'s' if lots > 1 else ''}",
                 f"entry {tr['time']} ₹{tr['prem']:g} → now ₹{p_now:g} ({pnl:+.0f}%)",
                 f"why: {why}", f"index {spot:.1f} (entry {tr['spot']:.1f})"]
        if left:
            lines.append(f"riding {left} lot: stop index {'below' if side == 'CE' else 'above'} {tr['stop']:.0f} "
                         f"({tr['stop_name']})" + (f" · next {tr['target_name']} {tr['target']:.0f}" if tr.get("target")
                                                  else " · no level left — rides to 15:15"))
        lines.append("alert only — no order placed")
        events.append({"kind": "exit", "title": title, "lines": lines, "side": side, "tr": tr, "lots": lots,
                       "final": not left, "p_now": p_now})
        if left:
            return
        parts = tr["parts"]
        n = sum(x["lots"] for x in parts)
        avg = sum(x["prem"] * x["lots"] for x in parts) / n if n else 0.0
        # 🔁 re-entry armed after a profit exit (never after a stop or 15:15): the trend may resume through the
        # level that ended the ride — the nearest level at / beyond the exit price in the trade's direction
        e, sg = self.e, (1 if side == "CE" else -1)
        count = tr.get("reentries", 0)
        if tr["prem"] and avg > tr["prem"] and tr.get("tag") != "TURN" and icon not in ("❌ STOP", "⏰ EXIT") \
                and count < int(cfg(e, "OITR_REENTRY_MAX", 2)) and e.get("OITR_REENTRY", "1") == "1":
            lv = [(x, nm) for x, nm in getattr(self, "lad", []) if sg * (x - spot) >= 0 and abs(x - spot) <= spot * 0.002]
            lvl, nm = (min(lv, key=lambda v: abs(v[0] - spot)) if lv else (spot, "exit price"))
            self.st.setdefault("reentry", {})[side] = {"trig": lvl, "name": nm, "count": count + 1,
                                                       "exit": icon, "at": hm}
        for L in self.log:
            if L["index"] == self.name and L["time"] == tr["time"] and L["side"] == side and not L.get("exit"):
                L.update(exit=hm, exit_prem=round(avg, 2), exit_pnl=round((avg / tr["prem"] - 1) * 100 if tr["prem"]
                                                                         else 0.0, 1),
                         exit_why=icon, exit_spot=spot, peak=tr.get("peak"), parts=parts)
        del self.st["open"][side]

    def profit(self, side: str, tr: dict, hm: str, spot: float, p_now: float, events: list) -> bool:
        """Profit protection on the premium itself, for moves that turn before a level is reached: half booked at
        +OITR_BOOK_PCT; once +OITR_LOCK_PCT was seen, what is left exits OITR_LOCK_TRAIL % under the peak.
        → True when something was sold."""
        e = self.e
        bookp, lock = cfg(e, "OITR_BOOK_PCT", 0), cfg(e, "OITR_LOCK_PCT", 0)
        if not p_now or not tr["prem"]:
            return False
        if bookp and tr["lots0"] > 1 and not tr.get("parts") and p_now >= tr["prem"] * (1 + bookp / 100):
            self.close(side, tr, hm, spot, p_now, (tr["lots0"] + 1) // 2, "💰 LOT 1",
                       f"premium up {(p_now / tr['prem'] - 1) * 100:.0f}% — half booked, the rest trails", events)
            return True
        if lock and tr.get("peak", 0.0) >= tr["prem"] * (1 + lock / 100):
            floor = max(tr["prem"], tr["peak"] * (1 - cfg(e, "OITR_LOCK_TRAIL", 8) / 100))
            if p_now <= floor:
                self.close(side, tr, hm, spot, p_now, tr["lots"], "🔒 LOCK",
                           f"premium peaked at ₹{tr['peak']:g} and fell to the profit lock ₹{floor:.2f}", events)
                return True
            if floor > tr.get("lock", 0.0) * 1.02:             # move the Kite stop up in steps of 2 %
                events.append({"kind": "info", "tr": tr, "p_now": p_now, "trail": True,
                               "quiet": "lock" in tr or bool(tr.get("parts")),
                               "title": f"🔒 {self.name} {side} profit lock ₹{floor:.1f}",
                               "lines": [f"🔒 {side} — {self.name} {tr['opt']} peak ₹{tr['peak']:g}: "
                                         f"exits if the premium falls to ₹{floor:.2f}"]})
                tr["lock"] = floor
        return False

    def fast(self, side: str, tr: dict, hm: str, spot: float, p_now: float, events: list) -> None:
        """The premium exits between two scans (every OITR_FAST_SEC s): −25 %, half at +BOOK %, the profit lock."""
        if not p_now or not tr["prem"]:
            return
        tr["last_p"], tr["peak"] = p_now, max(tr.get("peak", tr["prem"]), p_now)
        if p_now <= tr["prem"] * 0.75:
            self.close(side, tr, hm, spot, p_now, tr["lots"], "🚪 EXIT", "premium −25%", events)
        else:
            self.profit(side, tr, hm, spot, p_now, events)

    def run(self, rows: list[dict], per: dict, prev_per: dict, price, price_now,
            levels: list | None = None) -> tuple[list, dict, dict]:
        """price(side, spot) → (label, ts, token, ex, premium); price_now(trade) → premium now;
        levels: [(value, name)] — pivots, CPR, Supertrend."""
        e, st, now = self.e, self.st, rows[-1]
        hm, spot = now["time"], now["spot"]
        j, f = jump(rows, e), flow(rows, e)
        res, sup = walls(per, spot)
        fut = futures_state(rows)
        lad = ladder((levels or []) + ([(res, "CE wall")] if res else []) + ([(sup, "PE wall")] if sup else []), spot)
        self.lad = lad
        touch = spot * 0.0002                              # "near the level": ~5 NIFTY / ~16 SENSEX points
        buf = spot * cfg(e, "OITR_LEVEL_BUF", 0.05) / 100   # back through a level by this much = reversal
        events = []
        fr = fresh(same_set(rows))

        # exits first: level stop / level targets (lot by lot) / emergency exits
        for side, tr in list(st["open"].items()):
            sg = 1 if side == "CE" else -1
            p_now = price_now(tr)
            tr["last_p"], tr["last_spot"] = p_now, spot
            if p_now and tr["prem"]:
                tr["peak"] = max(tr.get("peak", tr["prem"]), p_now)
            if sg * (spot - tr["stop"]) <= 0:
                first = not tr.get("parts")
                self.close(side, tr, hm, spot, p_now, tr["lots"], "❌ STOP" if first else "🚪 EXIT",
                           (f"index broke the stop {tr['stop']:.0f} ({tr['stop_name']})" if first else
                            f"reversed from {tr['stop_name']} — index back through {tr['stop']:.0f}"), events)
                continue
            emergency = ""
            if bias_turned(rows, side, tr):
                emergency = (f"day bias turned {f['bias']} (was {tr.get('bias', '?')} at entry) — "
                             f"COI PCR {coi_pcr(now['ce_chg'], now['pe_chg'])}")
            elif j and j["big"] and j["dir"] != side:
                emergency = f"OI reversed — {jump_text(j)}"
            elif tr["prem"] and p_now and p_now <= tr["prem"] * 0.75:
                emergency = "premium −25%"
            elif hm >= EXIT_AT:
                emergency = "15:15 — day end"
            if emergency:
                self.close(side, tr, hm, spot, p_now, tr["lots"], "⏰ EXIT" if hm >= EXIT_AT and "15:15" in emergency
                           else "🚪 EXIT", emergency, events)
                continue
            # recent OI running against the trade: the 15-min flow points the other way on N fresh OI scans in a
            # row, the index is moving against it and the premium is lower than when the run started →
            # first time: book half and pull the stop to the nearest level behind the price; again: exit the rest
            if fr and fr[-1] is now:
                if f.get("dir") and f["dir"] != side:
                    if not tr.get("against_n"):
                        tr["against_p"] = p_now or tr["prem"]
                    tr["against_n"] = tr.get("against_n", 0) + 1
                else:
                    tr["against_n"] = 0
            n_need = int(cfg(e, "OITR_AGAINST_SCANS", 3))
            why = ""
            if n_need and tr.get("against_n", 0) >= n_need and sg * f.get("d_spot", 0) < 0 \
                    and p_now and p_now < tr.get("against_p", tr["prem"]):
                why = (f"OI running against the trade for {tr['against_n']} OI updates — {flow_text(f)} · "
                       f"premium ₹{tr['against_p']:g} → ₹{p_now:g}")
                tr["against_n"] = 0
            # fresh 5-min flow: only the newest OI (day totals now vs OITR_FRESH_MIN ago, same strike set). The side
            # against the trade (puts for a PE, calls for a CE) added ≥ OITR_FRESH_PCT % of the OI more than the
            # trade's side and ≥ OITR_FRESH_RATIO × it, and the ATM premium of the trade's side is lower than then.
            fmin = cfg(e, "OITR_FRESH_MIN", 5)
            if not why and fmin and fr and fr[-1] is now and mins(tr["time"], hm) >= fmin \
                    and mins(tr.get("fresh_at", "00:00"), hm) >= fmin:
                past = None
                for r in same_set(rows)[:-1]:
                    if mins(r["time"], hm) >= fmin:
                        past = r
                if past is not None and mins(past["time"], hm) <= fmin + 3:
                    d_ce, d_pe = now["ce_chg"] - past["ce_chg"], now["pe_chg"] - past["pe_chg"]
                    opp, mine = (d_pe, d_ce) if side == "PE" else (d_ce, d_pe)
                    pk = "pe_prem" if side == "PE" else "ce_prem"
                    need = (now["ce_oi"] + now["pe_oi"]) * cfg(e, "OITR_FRESH_PCT", 0.25) / 100
                    drop = cfg(e, "OITR_FRESH_DROP", 8) / 100
                    hit = (opp - mine >= need and (mine <= 0 or opp >= cfg(e, "OITR_FRESH_RATIO", 1.5) * mine)
                           and past[pk] and now[pk] <= past[pk] * (1 - drop)          # a real premium drop
                           and sg * (now["spot"] - past["spot"]) < 0)                 # index moving against
                    # confirmed on OITR_FRESH_CONFIRM (2) fresh OI updates in a row: one update can be one-sided
                    # (SENSEX calls and puts refresh at different moments; a dip reads all new OI as against)
                    tr["fresh_n"] = tr.get("fresh_n", 0) + 1 if hit else 0
                    if hit and tr["fresh_n"] >= int(cfg(e, "OITR_FRESH_CONFIRM", 2)):
                        lt = "ltp" in now
                        nce, npe = ("bearish OI", "bullish OI") if lt else ("calls", "puts")
                        n_opp, n_mine = (npe, nce) if side == "PE" else (nce, npe)
                        why = (f"fresh OI against the trade — last {mins(past['time'], hm)} min: {n_opp} {lakh(opp)} "
                               f"vs {n_mine} {lakh(mine)} lots ({tr['fresh_n']} updates) · ATM {side} "
                               f"₹{past[pk]:g} → ₹{now[pk]:g} · index {now['spot'] - past['spot']:+.0f}")
                        tr["fresh_at"], tr["fresh_n"] = hm, 0
            if why:
                if tr["lots"] > 1 and not tr.get("parts"):
                    near = [(x, nm) for x, nm in lad if sg * (spot - x) > touch and sg * (x - tr["stop"]) > 0]
                    if sg * (spot - tr["spot"]) > touch + buf:      # in profit: the entry is a candidate too
                        near.append((tr["spot"], "entry"))
                    if near:                                        # the nearest one behind the price
                        lvl, nm = max(near) if side == "CE" else min(near)
                        tr["stop"], tr["stop_name"] = lvl - sg * buf, nm
                    self.close(side, tr, hm, spot, p_now, (tr["lots"] + 1) // 2, "✂️ HALF",
                               why + f" — stop pulled to {tr['stop_name']} {tr['stop']:.0f}", events)
                else:
                    self.close(side, tr, hm, spot, p_now, tr["lots"], "🚪 EXIT", why, events)
                continue
            if self.profit(side, tr, hm, spot, p_now, events):
                continue
            if tr.get("target") and sg * (spot - tr["target"]) >= -touch:
                lvl, name = tr["target"], tr["target_name"]
                tr["stop"], tr["stop_name"] = lvl - sg * buf, name          # a reversal from this level ends the ride
                nxt = [(x, nm) for x, nm in lad if sg * (x - lvl) > 2 * touch]
                nxt.sort(key=lambda v: sg * v[0])
                tr["target"], tr["target_name"] = (nxt[0] if nxt else (None, ""))
                if tr["lots"] == tr["lots0"] and tr["lots0"] > 1:
                    self.close(side, tr, hm, spot, p_now, (tr["lots0"] + 1) // 2, "💰 LOT 1",
                               f"index reached {name} {lvl:.0f}", events)     # half, as the orders do
                elif tr["lots0"] == 1:
                    self.close(side, tr, hm, spot, p_now, 1, "💰 TARGET", f"index reached {name} {lvl:.0f}", events)
                else:
                    gain = (p_now / tr["prem"] - 1) * 100 if p_now and tr["prem"] else 0.0
                    events.append({"kind": "info", "tr": tr, "p_now": p_now, "trail": True,
                                   "title": f"📈 {self.name} {side} riding — passed {name}",
                                   "lines": [f"📈 {side} — {self.name} {tr['opt']} passed {name} {lvl:.0f} ({gain:+.0f}%)",
                                             f"stop now index {'below' if side == 'CE' else 'above'} {tr['stop']:.0f}"
                                             + (f" · next {tr['target_name']} {tr['target']:.0f}" if tr.get("target")
                                                else " · no level left — rides to 15:15"),
                                             "alert only — no order placed"]})

        # new alerts
        cand = []
        if j and j["signal"]:
            cand.append(("JUMP", j["signal"], j))
        if f.get("signal"):
            cand.append(("FLOW", f["signal"], f))
        turn = sharp_turn(rows, f["bias"]) if cfg(e, "OITR_TURN_LOTS", 0) and not cand else None
        if turn:
            cand.append(("TURN", turn[0], {"d_ce": f.get("d_ce", 0.0), "d_pe": f.get("d_pe", 0.0), "swing": turn[1],
                                           "run": turn[2]}))
        blocked_note = (j or {}).get("blocked") or f.get("blocked")
        for side, rec in list(st.get("reentry", {}).items()):
            other, sg = ("PE" if side == "CE" else "CE"), (1 if side == "CE" else -1)
            if self.window_ok(hm):                               # no time limit — only the day's entry window
                continue
            if st["open"] or sg * (spot - rec["trig"]) < touch:
                continue                                         # a trade is open / not back through the level
            want = "BULLISH" if side == "CE" else "BEARISH"
            pk = "ce_prem" if side == "CE" else "pe_prem"
            back = [r for r in rows[:-1] if mins(r["time"], hm) >= 3]
            past, d_ce, d_pe = fresh5(rows, e)
            opp, mine = (d_pe, d_ce) if side == "PE" else (d_ce, d_pe)
            need = (now["ce_oi"] + now["pe_oi"]) * cfg(e, "OITR_FRESH_PCT", 0.25) / 100
            no = ("day bias not " + want if f["bias"] != want else
                  "15-min flow against" if f.get("dir") == other else
                  "fresh 5-min OI against" if past is not None and opp - mine >= need
                  and (mine <= 0 or opp >= cfg(e, "OITR_FRESH_RATIO", 1.5) * mine) else
                  "premium not rising" if not back or now[pk] <= back[-1][pk] else "")
            if no:
                if rec.get("why_not") != no:
                    print(f"  {self.name} RE-ENTER {side} waiting: {no}")
                    rec["why_not"] = no
                continue
            cand.insert(0, ("REENTRY", side, {"d_ce": f.get("d_ce", 0.0), "d_pe": f.get("d_pe", 0.0),
                                              "swing": None, "rec": rec}))
        for kind, side, src in cand:
            other = "PE" if side == "CE" else "CE"
            why_not = self.window_ok(hm)
            if not why_not and side in st["open"]:
                why_not = f"{side} already open"
            if not why_not and other in st["open"]:
                why_not = f"{other} open — exits come from its levels"
            cool = cfg(e, "OITR_JUMP_COOLDOWN", 10) if kind == "JUMP" else 5 if kind == "TURN" else cfg(e, "OITR_COOLDOWN", 45)
            last = st.get(f"last_{kind}_{side}")
            if not why_not and last and mins(last, hm) < cool and kind != "REENTRY":
                why_not = "cooldown"
            wall = res if side == "CE" else sup
            if not why_not and wall and abs(wall - spot) / spot * 100 < cfg(e, "OITR_WALL_PCT", 0.15):
                why_not = f"at the {'resistance' if side == 'CE' else 'support'} wall {wall:g}"
            sg = 1 if side == "CE" else -1
            behind = sorted([(x, nm) for x, nm in lad if sg * (spot - x) > touch], key=lambda v: -sg * v[0])
            ahead = sorted([(x, nm) for x, nm in lad if sg * (x - spot) >= spot * cfg(e, "OITR_T1_MIN", 0.1) / 100],
                           key=lambda v: sg * v[0])
            if not why_not and not ahead:
                why_not = "no level ahead to take profit at"
            if why_not:
                if why_not != "cooldown" and "open" not in why_not:
                    print(f"  {self.name} {kind} {side} skipped: {why_not}")
                continue
            if kind == "JUMP":
                dce, dpe = src["dce"], src["dpe"]
            else:
                dce, dpe = src["d_ce"], src["d_pe"]
            mtype = (ltp_move(side, now["ltp"]) if "ltp" in now and kind != "REENTRY" else
                     move_type(side, dce, dpe) if dce or dpe else "trend resumed")
            loc, dist = where(per, prev_per, side, now["atm"], self.step, spot) if kind == "JUMP" else ("", 0.0)
            day_ok = f["bias"] == ("BULLISH" if side == "CE" else "BEARISH")
            flow_ok = kind == "FLOW" or f.get("dir") == side or \
                ("d_pe" in f and (f["d_pe"] - f["d_ce"] > 0) == (side == "CE"))
            tag = "STRONG" if flow_ok and day_ok else "AGAINST DAY" if f["bias"] != "NEUTRAL" and not day_ok \
                else "EARLY"
            if kind == "TURN":
                tag = "TURN"
            if kind not in ("REENTRY", "TURN") and tag in [x.strip().upper() for x in (e.get("OITR_SKIP_TAGS") or "").split(",")]:
                print(f"  {self.name} {kind} {side} skipped: {tag} signal (OITR_SKIP_TAGS)")
                continue
            opt, ts, tok, ex, prem = price(side, spot)
            prem = round(prem, 2)
            # stop: the nearest level behind the entry, minus the buffer, and at least OITR_STOP_PCT away
            min_gap = spot * cfg(e, "OITR_STOP_PCT", 0.1) / 100
            if behind:
                stop, stop_name = behind[0][0] - sg * buf, behind[0][1]
                if sg * (spot - stop) < min_gap:
                    stop = spot - sg * min_gap
            else:
                sw = src.get("swing") or spot
                stop, stop_name = (min(sw, spot - min_gap) if side == "CE" else max(sw, spot + min_gap)), "swing"
            lots0 = int(cfg(e, "OITR_LOTS", 2))
            if kind == "REENTRY":
                lots0 = max(1, round(lots0 * cfg(e, "OITR_REENTRY_SIZE", 1)))
            if kind == "TURN":
                lots0 = max(1, int(cfg(e, "OITR_TURN_LOTS", 1)))
            if tag == "EARLY" and cfg(e, "OITR_EARLY_LOTS", 0):
                lots0 = min(lots0, max(1, int(cfg(e, "OITR_EARLY_LOTS", 0))))
            t1, t1n = ahead[0]
            icon = "⚡" if kind == "JUMP" else "🔁" if kind == "REENTRY" else ("🟢" if side == "CE" else "🔴")
            lines = [f"{icon} BUY {side} — {self.name} {opt} @ ₹{prem:g}  [{tag}] · {lots0} lots",
                     f"type: {mtype}" + (f" {loc}" if loc else "") + (f" · {fut}" if fut else ""),
                     (f"why: trend resumed — index back through {src['rec']['name']} {src['rec']['trig']:.0f} after "
                      f"the {src['rec']['exit']} exit in profit at {src['rec']['at']} (re-entry "
                      f"{src['rec']['count']} of {int(cfg(e, 'OITR_REENTRY_MAX', 2))})" if kind == "REENTRY" else
                      f"why: sharp turn — index ran {-src['run']:+.0f} to {src['swing']:.0f} and is back "
                      f"{spot - src['swing']:+.0f}" if kind == "TURN" else
                      f"why: {jump_text(src) if kind == 'JUMP' else flow_text(src)}"),
                     (f"15-min: {flow_text(f)}" if kind == "JUMP" else
                      f"day: {f['bias']} · CE chg {lakh(now['ce_chg'])} · PE chg {lakh(now['pe_chg'])} lots · "
                      f"COI PCR {coi_pcr(now['ce_chg'], now['pe_chg'])}"),
                     *([f"OI+LTP: {ltp_text(now['ltp'])}"] if "ltp" in now else []),
                     f"stop: index {'below' if side == 'CE' else 'above'} {stop:.0f} ({stop_name})"
                     + (f" · premium ₹{prem * 0.75:.1f} (−25%)" if prem else ""),
                     f"lot 1: book at {t1n} {t1:.0f} · lot 2 rides: "
                     + (" → ".join(f"{nm} {x:.0f}" for x, nm in ahead[1:3]) or "to 15:15")
                     + " (exit if it reverses from a level)",
                     f"suggestion: {suggest(side, kind, mtype, fut, tag, dist)}",
                     "alert only — no order placed"]
            if kind == "JUMP":
                lines.insert(4, f"day: {f['bias']} · CE chg {lakh(now['ce_chg'])} · PE chg {lakh(now['pe_chg'])} "
                                f"lots · COI PCR {coi_pcr(now['ce_chg'], now['pe_chg'])}")
            st["open"][side] = {"time": hm, "spot": spot, "stop": stop, "stop_name": stop_name, "target": t1,
                                "target_name": t1n, "opt": opt, "ts": ts, "token": tok, "ex": ex, "prem": prem,
                                "tag": tag, "bias": f["bias"], "lots": lots0, "lots0": lots0,
                                "reentries": src["rec"]["count"] if kind == "REENTRY" else 0}
            st["reentry"] = {}                           # a new trade starts a new trend
            if kind != "REENTRY":
                st[f"last_{kind}_{side}"] = hm
            self.log.append({"lot": self.lot, "lots0": lots0, "index": self.name, "time": hm, "kind": kind,
                             "side": side, "tag": tag, "type": mtype,
                             "opt": opt, "ts": ts, "token": tok, "ex": ex, "prem": prem, "spot": spot})
            events.append({"kind": "alert", "alert": kind, "side": side, "tag": tag, "tr": st["open"][side],
                           "title": f"{icon} {self.name} BUY {side} — " + ("OI jump" if kind == "JUMP" else
                                    "RE-ENTER, trend resumed" if kind == "REENTRY" else "sharp turn" if kind == "TURN" else "15-min OI flow"),
                           "lines": lines})
            break                                        # one alert per index per minute
        info = {"j": j, "f": f, "res": res, "sup": sup, "fut": fut, "blocked": blocked_note, "ladder": lad}
        return events, info, st


def summary_line(name: str, now: dict, info: dict) -> str:
    f = info["f"]
    return (f"{name} {now['spot']:.1f} · {f['bias']} (diff {f['diff_pct']:+.0f}%) · CE chg {lakh(now['ce_chg'])} · "
            f"PE chg {lakh(now['pe_chg'])} lots · COI PCR {coi_pcr(now['ce_chg'], now['pe_chg'])} · "
            f"PCR {now['pe_oi'] / max(now['ce_oi'], 1):.2f} · Vol PCR {now['pe_vol'] / max(now['ce_vol'], 1):.2f}"
            + (f" · OI+LTP (CE chg = bearish, PE chg = bullish; raw CE {lakh(now['ce_raw'])} PE {lakh(now['pe_raw'])}):"
               f" {ltp_text(now['ltp'])}" if "ltp" in now else ""))


def detail_lines(name: str, rows: list, info: dict, st: dict, lot: int) -> list:
    """Extra log lines each minute: spot and its move, ATM premiums, futures basis, walls, the nearest levels, and
    for an open trade its live premium, ₹ P&L, stop / next level distances and the Kite SL."""
    now = rows[-1]
    spot, first = now["spot"], rows[0]["spot"]
    prev = rows[-2]["spot"] if len(rows) > 1 else spot
    fut = now.get("fut") or 0
    out = [f"   {name} spot {spot:,.1f} ({spot - prev:+.1f} 1m · {spot - first:+.1f} since {rows[0].get('time', 'open')}) · ATM {now['atm']:g} "
           f"CE ₹{now['ce_prem']:g} PE ₹{now['pe_prem']:g}"
           + (f" · fut {fut:,.1f} (basis {fut - spot:+.1f})" if fut else "")
           + (f" · walls CE {info['res']:g} ({info['res'] - spot:+.0f}) / PE {info['sup']:g} ({info['sup'] - spot:+.0f})"
              if info.get("res") and info.get("sup") else "")]
    lad = info.get("ladder") or []
    dn = sorted([x for x in lad if x[0] < spot], key=lambda v: -v[0])[:2]
    up = sorted([x for x in lad if x[0] >= spot], key=lambda v: v[0])[:2]
    if lad:
        out.append("   levels: below " + (" · ".join(f"{nm} {x:,.0f} ({x - spot:+.0f})" for x, nm in dn) or "none")
                   + " | above " + (" · ".join(f"{nm} {x:,.0f} ({x - spot:+.0f})" for x, nm in up) or "none"))
    for side, tr in (st.get("open") or {}).items():
        p, ent, n = tr.get("last_p") or 0.0, tr.get("prem") or 0.0, tr.get("lots") or 1
        pos = tr.get("pos") or {}
        qty = pos.get("qty") or n * lot
        pnl = (p - (pos.get("fill") or ent)) * qty if p and ent else 0.0
        line = (f"   OPEN {tr['opt']} ×{n} lots ({qty}) since {tr['time']} · in ₹{pos.get('fill') or ent:g} · now ₹{p:g}"
                + (f" ({(p / ent - 1) * 100:+.1f}%, {'+' if pnl >= 0 else '−'}₹{abs(pnl):,.0f})" if p and ent else "")
                + (f" · peak ₹{tr['peak']:g}" if tr.get("peak") else "")
                + f" · stop {tr['stop']:,.0f} {tr.get('stop_name', '')} ({tr['stop'] - spot:+.0f})")
        if not pos.get("qty") and tr["time"] != now["time"]:
            line += " · PAPER — no real position"
        if tr.get("target"):
            line += f" · next {tr.get('target_name', '')} {tr['target']:,.0f} ({tr['target'] - spot:+.0f})"
        if pos.get("trail"):
            line += f" · Kite SL ₹{pos['trail']:g}"
        if tr.get("parts"):
            line += f" · booked {sum(x['lots'] for x in tr['parts'])} lots"
        if tr.get("against_n"):
            line += f" · OI against {tr['against_n']}/3"
        out.append(line)
    return out


def star_both(all_events: dict, infos: dict) -> None:
    """⭐ when the other index has a big jump the same way in the same minute."""
    for n, evs in all_events.items():
        for ev in evs:
            if ev["kind"] == "alert" and ev["alert"] == "JUMP":
                others = [m for m, inf in infos.items() if m != n and inf["j"] and inf["j"]["big"]
                          and inf["j"]["dir"] == ev["side"]]
                if others:
                    ev["title"] = "⭐ " + ev["title"]
                    ev["lines"].insert(1, f"⭐ BOTH INDEXES — {', '.join(others)} jumped the same way this minute")


def scorecard(kite: KiteConnect, log: list, day: datetime.date, minute_data=None) -> tuple[str, list]:
    """Best move 15 / 30 min after each alert, and its exit result."""
    lines, rows = [], []
    for L in log:
        try:
            if minute_data is not None:
                bars = minute_data(L)
            else:
                t0 = datetime.datetime.combine(day, datetime.datetime.strptime(L["time"], "%H:%M").time())
                c = kite.historical_data(L["token"], t0, datetime.datetime.combine(day, datetime.time(15, 30)), "minute")
                bars = [(x["date"].strftime("%H:%M"), x["high"], x["low"], x["close"]) for x in c]
                time.sleep(0.35)
        except Exception as ex:
            print(f"scorecard {L['opt']}: {ex}")
            bars = []
        p = L["prem"] or (bars[0][3] if bars else 0)
        def best(m):
            hs = [h for t, h, _, _ in bars if 0 < mins(L["time"], t) <= m]
            return (max(hs) / p - 1) * 100 if hs and p else 0.0
        b15, b30 = best(15), best(30)
        res = f"{L.get('exit_why', 'open')} {L.get('exit_pnl', 0):+.0f}%" if L.get("exit") else "open"
        lines.append(f"{L['time']} {L['index']} {L['kind']} {L['side']} [{L['tag']}] ₹{p:g} · best 15m {b15:+.0f}% · "
                     f"30m {b30:+.0f}% · {res}")
        rows.append({**{k: L.get(k) for k in ("time", "index", "kind", "side", "tag", "type", "opt", "prem", "exit",
                                               "exit_prem", "exit_pnl", "exit_why")},
                     "best15_pct": round(b15, 1), "best30_pct": round(b30, 1)})
    won = sum(1 for r in rows if (r["exit_pnl"] or 0) > 0)
    head = f"{len(rows)} alerts · {won} closed in profit · avg best-30m {sum(r['best30_pct'] for r in rows) / max(len(rows), 1):+.0f}%"
    return head + "\n" + "\n".join(lines), rows


def trade_rs(L: dict) -> float:
    """₹ of a closed trade: the Kite fills where the bot has them, else the alert premiums."""
    ent, lot = L.get("fill") or L.get("prem") or 0.0, L.get("lot") or 1
    parts = L.get("parts") or [{"prem": L.get("exit_prem") or 0.0, "lots": L.get("lots0") or 1}]
    return sum(((x.get("fill") or x["prem"]) - ent) * lot * x["lots"] for x in parts if x["prem"]) if ent else 0.0


def money(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}₹{abs(v):,.0f}"


def day_report(log: list, day: datetime.date, ranges: dict) -> str:
    """Every alert of the day: entry, exit, time held, index move, option result and ₹ for the lots held.
    REAL (bought in Kite) and PAPER trades are added up apart; alerts that were not bought count in neither."""
    out, groups, reasons = [], {"REAL": [], "PAPER": []}, {}
    for i, L in enumerate(log, 1):
        kind = "REAL" if L.get("real") else "PAPER"
        ent, n0 = L.get("fill") or L.get("prem") or 0.0, L.get("lots0") or 1
        if L.get("no_order") or not L.get("exit"):
            out.append(f"{i}. {L['time']} {L['index']} {L['opt']} [{L['tag']}] in ₹{ent:g} · "
                       + ("not bought" if L.get("no_order") else f"{kind} · still open"))
            continue
        ex = L.get("exit_prem") or 0.0
        parts = L.get("parts") or [{"time": L["exit"], "prem": ex, "lots": n0, "why": L.get("exit_why", "")}]
        rs = trade_rs(L)
        groups[kind].append((L, rs))
        out_p = [(x, x.get("fill") or x["prem"]) for x in parts]
        n = sum(x["lots"] for x in parts)
        avg = sum(p * x["lots"] for x, p in out_p) / n if n else 0.0
        held = mins(L["time"], L["exit"])
        mv = (L.get("exit_spot") or L["spot"]) - L["spot"]
        against = (mv > 0) == (L["side"] == "PE") and mv != 0
        best = ""
        if L.get("peak") and ent and L["peak"] > avg * 1.02:
            best = f" · best ₹{round(L['peak'], 2):g} ({(L['peak'] / ent - 1) * 100:+.0f}%)"
        outs = "\n".join(f"   out {x['time']} {x['why']} ₹{p:g} ×{x['lots']} "
                         f"({(p / ent - 1) * 100 if ent and p else 0:+.0f}%)" for x, p in out_p)
        out.append(f"{i}. {L['time']} {L['index']} {L['opt']} [{L['tag']}] {kind} ×{n0} lot{'s' if n0 > 1 else ''}\n"
                   f"   in ₹{ent:g} · index {L['spot']:,.0f}\n{outs}{best}\n"
                   f"   held {held // 60}h {held % 60}m · index {mv:+.0f}{' against' if against else ''} · "
                   f"avg {(avg / ent - 1) * 100 if ent and avg else 0:+.0f}% · {money(rs)}")
        for x, p in out_p:
            c = reasons.setdefault((kind, x["why"]), [0, 0.0])
            c[0] += 1
            c[1] += (p - ent) * (L.get("lot") or 1) * x["lots"] if ent and p else 0.0
    head = [f"📋 OI trend report {day:%d %b}"]
    for n, (hi, lo, cl) in ranges.items():
        head.append(f"{n}: high {hi:,.1f} · low {lo:,.1f} · close {cl:,.1f}")
    if not log:
        return "\n".join(head + ["no alerts today"])
    for kind, g in groups.items():
        if not g:
            continue
        won, lost = [v for _, v in g if v > 0], [v for _, v in g if v <= 0]
        head.append(f"{kind} {money(sum(v for _, v in g))} · {len(won)} winners (+₹{sum(won):,.0f}) · "
                    f"{len(lost)} losers (−₹{abs(sum(lost)):,.0f})")
        tags: dict = {}
        for L, v in g:
            tags.setdefault(L["tag"], []).append(v)
        head.append("   " + " · ".join(f"{t} {len(v)}: {money(sum(v))}" for t, v in tags.items()))
    if not any(groups.values()):
        head.append("no trade closed")
    n_no = sum(1 for L in log if L.get("no_order"))
    tail = ["", f"{len(log)} alerts · {sum(1 for L in log if L.get('real'))} bought in Kite · {n_no} not bought",
            "by exit reason:"] + \
        [f"  {k} {w or '?'}: {c} · {money(v)}" for (k, w), (c, v) in sorted(reasons.items(), key=lambda kv: kv[1][1])]
    return ("\n".join(head) + "\n\n" + "\n\n".join(out) + "\n" + "\n".join(tail) +
            "\n\nREAL = Kite fills where known, else the live price at the exit; no brokerage")


def push_long(topic: str, title: str, body: str) -> bool:
    """ntfy keeps a message to ~4 KB: split on alert boundaries."""
    parts, cur = [], ""
    for block in body.split("\n\n"):
        if cur and len((cur + "\n\n" + block).encode()) > 3800:
            parts.append(cur)
            cur = block
        else:
            cur = f"{cur}\n\n{block}" if cur else block
    parts.append(cur)
    ok = [push(topic, title + (f" ({i}/{len(parts)})" if len(parts) > 1 else ""), ptxt, "default")
          for i, ptxt in enumerate(parts, 1)]
    return all(ok)


def send_report(e: dict, today: datetime.date, dry: bool = False) -> None:
    day = DATA / str(today)
    sp = day / "state.json"
    state = json.loads(sp.read_text()) if sp.exists() else {}
    log = state.get("_log", [])
    ranges = {}
    for n in names_of(e):
        p = day / f"{n}.csv"
        if p.exists():
            with p.open() as fh:
                sp_ = [float(r["spot"]) for r in csv.DictReader(fh)]
            if sp_:
                ranges[n] = (max(sp_), min(sp_), sp_[-1])
    text = day_report(log, today, ranges)
    tries = state.get("_report_tries", 0)
    if not tries or state.get("_report"):              # a retry does not print it again
        print(text)
    if not dry:
        # alerts as separate blocks so a long day splits cleanly
        sent = push_long(e.get("OITR_TOPIC") or "oi-change-alert-index", f"📋 OI trend report {today:%d %b}",
                         text)
        state["_report_tries"] = tries + 1
        if log and not tries:
            try:
                _, rows = scorecard(kite_of(e), log, today)
                write_csv(day / "scorecard.csv", rows)
            except Exception as ex:
                print(f"scorecard.csv: {ex}")
        state["_report"] = sent                      # not delivered: tried again every 10 min until 16:30
        if day.exists():
            (day / "report.txt").write_text(text)
        if sp.exists():
            sp.write_text(json.dumps(state))


# ───────────────────────── live ─────────────────────────

def tick(x: float, size: float = 0.05) -> float:
    return round(round(x / size) * size, 2)


def order_wait(kite: KiteConnect, oid) -> tuple[str, str, float, int]:
    """Wait ~8 s for an order → (status, message, average price, filled qty); cancels it if still open."""
    status, why, avg, filled = "OPEN", "", 0.0, 0
    for _ in range(4):
        time.sleep(2)
        try:
            h = kite.order_history(oid)[-1]
            status, why = h.get("status", status), h.get("status_message") or ""
            avg, filled = float(h.get("average_price") or 0), int(h.get("filled_quantity") or 0)
            if status in ("COMPLETE", "REJECTED", "CANCELLED"):
                return status, why, avg, filled
        except Exception:
            pass
    try:
        kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=oid)
        time.sleep(1)
        h = kite.order_history(oid)[-1]
        avg, filled = float(h.get("average_price") or 0), int(h.get("filled_quantity") or 0)
    except Exception:
        pass
    return "CANCELLED", "not filled in 8 s", avg, filled


def net_qty(kite: KiteConnect, ts: str, product: str) -> int:
    for p in kite.positions().get("net", []):
        if p["tradingsymbol"] == ts and p["product"] == product:
            return int(p["quantity"])
    return 0


def buy_trade(kite: KiteConnect, e: dict, tr: dict, lot: int, product: str) -> str:
    """LIMIT BUY lots × lot of the alert's option just above the ask; on a fill, a stop-loss SELL in Kite
    OITR_SAFETY_SL % below as a safety net (the bot's own level exits come first). Fills go in tr["pos"]."""
    ts, ex = tr["ts"], tr["ex"]
    try:
        q = kite_read(lambda: kite.quote([f"{ex}:{ts}"]), f"{ts} price before the order")[f"{ex}:{ts}"]
    except Exception as ex_:
        return f"no order — ⚠️ price check failed ({ex_})"
    qty = 0
    try:
        ask = float(((q.get("depth") or {}).get("sell") or [{}])[0].get("price") or 0)
        ref = max(ask, float(q.get("last_price") or 0))
        price = tick(ref * 1.005)
        cap = int(tr.get("lots0") or cfg(e, "OITR_LOTS", 2))
        try:                                             # as many lots as the funds cover, up to OITR_LOTS
            m = kite_read(lambda: kite.margins(segment="equity"), "funds check", (1.0,))
            avail = float(m.get("net") or m.get("available", {}).get("live_balance") or 0)
            n = min(cap, int(avail // (lot * price * 1.02)))
        except Exception as ex_:
            print(f"funds check failed ({ex_!r}) — trying {cap} lots")
            avail, n = None, cap
        if n < 1:
            return (f"no order — funds ₹{avail:,.0f} < 1 lot ({lot} × ₹{price:g} = ₹{lot * price:,.0f})"
                    if avail is not None else "no order — no funds")
        qty = lot * n
        tr["sent"] = True                                # an order went to Kite: counts for OITR_MAX_ORDERS
        oid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=ex, tradingsymbol=ts,
                               transaction_type=kite.TRANSACTION_TYPE_BUY, quantity=qty, product=product,
                               order_type=kite.ORDER_TYPE_LIMIT, price=price, tag="oitrend")
    except Exception as ex_:
        return f"order ✗ BUY {ts} {qty} — {ex_}"
    status, why, avg, filled = order_wait(kite, oid)
    if not filled:
        return f"order ✗ BUY {ts} {qty} @ ₹{price:g} — {status}" + (f": {why}" if why else "")
    avg = avg or price
    tr["pos"] = {"qty": filled, "fill": avg, "product": product, "lot": lot}
    txt = f"order ✓ BUY {ts} {filled // lot} lot{'s' if filled // lot != 1 else ''} ({filled}) @ ₹{avg:g} {product}" \
        + (f" (part of {qty})" if filled < qty else "")
    pct = cfg(e, "OITR_SAFETY_SL", 30)
    if pct:
        trig = max(0.05, tick(avg * (1 - pct / 100)))
        try:
            sid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=ex, tradingsymbol=ts,
                                   transaction_type=kite.TRANSACTION_TYPE_SELL, quantity=filled, product=product,
                                   order_type=kite.ORDER_TYPE_SL, price=max(0.05, tick(trig * 0.95)),
                                   trigger_price=trig, tag="oitrend")
            tr["pos"]["sl_oid"], tr["pos"]["trail"] = str(sid), trig
            txt += f"\nsafety stop in Kite: ₹{trig:g} (−{pct:g}%)"
        except Exception as ex_:
            txt += f"\n⚠️ safety stop failed ({ex_}) — bot exits still run every minute"
    return txt


def sell_qty(kite: KiteConnect, ts: str, ex: str, qty: int, product: str, got: dict | None = None) -> tuple[int, str]:
    """LIMIT SELL up to qty (never more than the open position) at LTP − 2 % → (sold, text); got["avg"] = fill."""
    try:
        have = kite_read(lambda: net_qty(kite, ts, product), f"{ts} position check")
    except Exception as ex_:
        return 0, f"sell ✗ {ts} {qty} — position check failed ({ex_})"
    qty = min(qty, have)
    if qty <= 0:
        return 0, f"no open position in {ts} (already closed)"
    try:
        ltp = float(kite_read(lambda: kite.ltp([f"{ex}:{ts}"]), f"{ts} price before the sell")[f"{ex}:{ts}"]["last_price"])
        oid = kite.place_order(variety=kite.VARIETY_REGULAR, exchange=ex, tradingsymbol=ts,
                               transaction_type=kite.TRANSACTION_TYPE_SELL, quantity=qty, product=product,
                               order_type=kite.ORDER_TYPE_LIMIT, price=max(0.05, tick(ltp * 0.98)), tag="oitrend")
    except Exception as ex_:
        return 0, f"sell ✗ {ts} {qty} — {ex_}"
    status, why, avg, filled = order_wait(kite, oid)
    if not filled:
        return 0, f"sell ✗ {ts} {qty} — {status}" + (f": {why}" if why else "")
    if got is not None:
        got["avg"] = avg
    return filled, f"order ✓ SELL {ts} {filled} @ ₹{avg:g}" + (f" (of {qty})" if filled < qty else "")


def trail_price(e: dict, pos: dict, p_now: float) -> float:
    """Kite safety stop after a level is reached: OITR_TRAIL_SL (8) % under the premium at that level,
    never below the buy price (break-even) and never lower than before."""
    pct = cfg(e, "OITR_TRAIL_SL", 8)
    if not p_now:
        return pos.get("trail", 0.0) or tick(pos["fill"] * 0.7)
    want = max(pos.get("trail", 0.0), pos["fill"], p_now * (1 - pct / 100))
    return tick(min(want, p_now * 0.97))           # a SELL stop must sit under the price, or it fires at once


def place_stop(kite: KiteConnect, tr: dict, trig: float) -> str:
    pos = tr["pos"]
    trig = max(0.05, tick(trig))
    pos["sl_oid"] = str(kite.place_order(variety=kite.VARIETY_REGULAR, exchange=tr["ex"], tradingsymbol=tr["ts"],
                                         transaction_type=kite.TRANSACTION_TYPE_SELL, quantity=pos["qty"],
                                         product=pos["product"], order_type=kite.ORDER_TYPE_SL,
                                         price=max(0.05, tick(trig * 0.95)), trigger_price=trig, tag="oitrend"))
    pos["trail"] = trig
    return f"safety stop in Kite: {pos['qty']} @ ₹{trig:g}"


def trail_stop(kite: KiteConnect, e: dict, tr: dict, p_now: float) -> str:
    """Move the Kite safety stop up as the ride passes a level."""
    pos = tr.get("pos")
    if not pos or pos.get("qty", 0) <= 0:
        return ""
    trig = trail_price(e, pos, p_now)
    if trig <= pos.get("trail", 0.0) + 0.04:
        return ""
    try:
        if pos.get("sl_oid"):
            kite.modify_order(variety=kite.VARIETY_REGULAR, order_id=pos["sl_oid"], trigger_price=trig,
                              price=max(0.05, tick(trig * 0.95)))
            pos["trail"] = trig
            return f"safety stop in Kite moved up: {pos['qty']} @ ₹{trig:g}"
        return place_stop(kite, tr, trig)
    except Exception as ex_:
        return f"⚠️ safety stop not moved ({ex_})"


def sell_trade(kite: KiteConnect, tr: dict, lots: int, final: bool, pending: list, e: dict | None = None,
               p_now: float = 0.0) -> str:
    """Sell `lots` of a bot position (all that is left when final); keeps the Kite safety stop in step."""
    pos = tr.get("pos")
    if not pos or pos.get("qty", 0) <= 0:
        return "no position held — nothing to sell"
    held = pos["qty"] // pos["lot"]                        # first level books half (1 of 2, 2 of 4; 1 of 1)
    want = pos["qty"] if final else min(pos["qty"], pos["lot"] * max(1, (held + 1) // 2))
    sid = pos.get("sl_oid")
    if sid:
        try:
            kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=sid)
        except Exception:
            pass
        pos["sl_oid"] = None
    got: dict = {}
    sold, txt = sell_qty(kite, tr["ts"], tr["ex"], want, pos["product"], got)
    if sold == want and got.get("avg") and tr.get("parts"):
        tr["parts"][-1]["fill"] = got["avg"]               # the real sell price, for the report
    pos["qty"] -= sold
    if sold < want and "no open position" not in txt:
        pending.append({"ts": tr["ts"], "ex": tr["ex"], "qty": want - sold, "product": pos["product"]})
        txt += f" — retrying {want - sold} next minute"
    elif "no open position" in txt:
        pos["qty"] = 0
    if pos["qty"] > 0 and not final:                      # safety stop back for what is left — trailed up
        try:
            txt += "\n" + place_stop(kite, tr, trail_price(e or {}, pos, p_now))
        except Exception as ex_:
            txt += f"\n⚠️ safety stop not re-placed ({ex_})"
    return txt


def exit_price(orders: list, tr: dict, sold: int, sl_hit: bool) -> float:
    """Average price of the `sold` qty that closed this trade: the filled Kite stop, else the latest hand sells of
    the option since the entry — not every sell of the day, the option may have been traded by hand before. 0 = n/a."""
    sid = str((tr.get("pos") or {}).get("sl_oid"))

    def at(o) -> str:                                      # "YYYY-MM-DD HH:MM:SS" sorts by time
        return str(o.get("exchange_timestamp") or o.get("order_timestamp") or "")

    sells = [o for o in orders if o.get("tradingsymbol") == tr["ts"] and o.get("transaction_type") == "SELL"
             and int(o.get("filled_quantity") or 0) > 0 and at(o)[11:16] >= tr["time"]
             and (str(o.get("order_id")) == sid if sl_hit else o.get("tag") != "oitrend")]
    left, total = sold, 0.0
    for o in sorted(sells, key=at, reverse=True):
        n = min(left, int(o["filled_quantity"]))
        total += float(o.get("average_price") or 0) * n
        left -= n
        if not left:
            break
    return round(total / (sold - left), 2) if sold > left else 0.0


def sync_manual(kite: KiteConnect, state: dict, names: list, hm: str, spots: dict) -> list:
    """A bot position closed outside the bot (sold by hand in Kite, or the Kite safety stop filled):
    cancel its safety stop, close the trade in the bot's state and log, so the next alert can trade.
    A part sold by hand: the bot's qty and the safety stop follow the position. → [(title, lines)]."""
    out = []
    held = [(n, side, tr) for n in names for side, tr in state.get(n, {}).get("open", {}).items()
            if (tr.get("pos") or {}).get("qty", 0) > 0]
    if not held:
        return out
    net = {(p["tradingsymbol"], p["product"]): int(p["quantity"]) for p in kite.positions().get("net", [])}
    orders = None
    for name, side, tr in held:
        pos = tr["pos"]
        have = max(0, net.get((tr["ts"], pos["product"]), 0))
        if have >= pos["qty"]:
            continue
        if orders is None:
            orders = kite.orders()
        sl_hit = any(str(o.get("order_id")) == str(pos.get("sl_oid")) and o.get("status") == "COMPLETE"
                     for o in orders)
        sold = pos["qty"] - have
        px = exit_price(orders, tr, sold, sl_hit)
        if not px:
            px = round(float(kite.ltp([f"{tr['ex']}:{tr['ts']}"])[f"{tr['ex']}:{tr['ts']}"]["last_price"]), 2)
        icon = "🛟 KITE SL" if sl_hit else "✋ MANUAL"
        pnl = (px / tr["prem"] - 1) * 100 if tr.get("prem") else 0.0
        if have == 0:                                      # all gone: close the trade
            if pos.get("sl_oid") and not sl_hit:
                try:
                    kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=pos["sl_oid"])
                except Exception:
                    pass
            pos.update(qty=0, sl_oid=None)
            parts = tr.setdefault("parts", []) + [{"time": hm, "prem": px, "lots": tr.get("lots", 1), "why": icon,
                                                   "spot": spots.get(name, tr["spot"])}]
            n = sum(x["lots"] for x in parts)
            avg = sum(x["prem"] * x["lots"] for x in parts) / n if n else px
            for L in state.get("_log", []):
                if L["index"] == name and L["time"] == tr["time"] and L["side"] == side and not L.get("exit"):
                    L.update(exit=hm, exit_prem=round(avg, 2), exit_pnl=round((avg / tr["prem"] - 1) * 100, 1)
                             if tr.get("prem") else 0.0, exit_why=icon, exit_spot=spots.get(name, tr["spot"]),
                             peak=tr.get("peak"), parts=parts)
            del state[name]["open"][side]
            state["_pending_sells"] = [x for x in state.get("_pending_sells", []) if x["ts"] != tr["ts"]]
            out.append((f"{icon} {name} {side} closed — {pnl:+.0f}%",
                        [f"{icon} {side} — {name} {tr['opt']}: position closed outside the bot ({sold} qty)",
                         f"entry {tr['time']} ₹{tr['prem']:g} → ₹{px:g} ({pnl:+.0f}%)",
                         "bot trade closed · safety stop cancelled · next alert can trade"]))
        else:                                              # part sold by hand: follow the position
            pos["qty"] = have
            txt = f"bot now holds {have}"
            if pos.get("sl_oid"):
                try:
                    kite.modify_order(variety=kite.VARIETY_REGULAR, order_id=pos["sl_oid"], quantity=have)
                    txt += f" · safety stop set to {have}"
                except Exception as ex_:
                    txt += f" · ⚠️ safety stop qty not changed ({ex_})"
            out.append((f"✋ {name} {side} — {sold} sold by hand",
                        [f"✋ {side} — {name} {tr['opt']}: {sold} qty sold outside the bot @ ~₹{px:g}", txt]))
    return out


def do_orders(kite: KiteConnect, e: dict, state: dict, all_events: dict, lots_of: dict, hm: str) -> None:
    """OITR_AUTO_TRADE=1: place / close real orders for this minute's alerts and exits."""
    product = "NRML" if (e.get("OITR_PRODUCT") or "MIS").upper() == "NRML" else "MIS"
    allow = [x.strip().upper() for x in (e.get("OITR_TRADE_NAMES") or "NIFTY,SENSEX").split(",") if x.strip()]
    pending = state.setdefault("_pending_sells", [])
    for p in list(pending):                                  # sells that did not fill last minute
        pending.remove(p)
        sold, txt = sell_qty(kite, p["ts"], p["ex"], p["qty"], p["product"])
        print(f"[{hm}] retry: {txt}")
        if sold < p["qty"] and "no open position" not in txt:
            pending.append(dict(p, qty=p["qty"] - sold))
    max_orders = int(cfg(e, "OITR_MAX_ORDERS", 20))
    for name, evs in all_events.items():
        for ev in evs:
            tr = ev.get("tr")
            if not tr:
                continue
            if ev["kind"] == "alert":
                if name not in allow:
                    txt = f"no order — {name} not in OITR_TRADE_NAMES"
                elif state.get("_orders", 0) >= max_orders:
                    txt = f"no order — {max_orders} orders already today (OITR_MAX_ORDERS)"
                else:
                    try:
                        txt = buy_trade(kite, e, tr, lots_of[name], product)
                    except Exception as ex_:
                        txt = f"⚠️ order step failed ({ex_!r}) — check Kite"
                    if tr.pop("sent", None):                    # no funds / no price: nothing sent, not counted
                        state["_orders"] = state.get("_orders", 0) + 1
                    got = (tr.get("pos") or {}).get("qty", 0) // lots_of[name]
                    if got:
                        for L in state.get("_log", []):
                            if L["index"] == name and L["time"] == tr["time"] and L["side"] == ev["side"]:
                                L.update(real=True, fill=tr["pos"]["fill"])
                    if got and got != tr["lots"]:               # funds bought fewer lots: exits must count the real ones
                        tr["lots"] = tr["lots0"] = got
                        for L in state.get("_log", []):
                            if L["index"] == name and L["time"] == tr["time"] and L["side"] == ev["side"]:
                                L["lots0"] = got
                if not (tr.get("pos") or {}).get("qty", 0):
                    ev["title"] = f"⚪ NOT BOUGHT — {name} {ev['side']} signal"
            elif ev["kind"] == "exit":
                try:
                    txt = sell_trade(kite, tr, ev["lots"], ev["final"], pending, e, ev.get("p_now") or 0.0)
                except Exception as ex_:
                    txt = f"⚠️ sell step failed ({ex_!r}) — check Kite positions now"
                    pos = tr.get("pos") or {}
                    if ev["final"] and pos.get("qty", 0) > 0 and not any(p["ts"] == tr["ts"] for p in pending):
                        pending.append({"ts": tr["ts"], "ex": tr["ex"], "qty": pos["qty"], "product": pos["product"]})
            elif ev.get("trail"):
                txt = trail_stop(kite, e, tr, ev.get("p_now") or 0.0)
                if not txt:
                    continue
            else:
                continue
            ev["lines"] = [x for x in ev["lines"] if x != "alert only — no order placed"] + txt.split("\n")
            if "✗" in txt or "⚠️" in txt:
                ev["title"] = "⚠️ " + ev["title"]
    # no paper trades: an alert that was not bought is dropped, so it cannot block the index's next alert
    for name in lots_of:
        for side, tr in list(state.get(name, {}).get("open", {}).items()):
            if (tr.get("pos") or {}).get("qty", 0) > 0:
                continue
            del state[name]["open"][side]
            if tr.get("pos"):                                   # bought, but nothing is left in Kite
                parts = tr.get("parts") or []
                n = sum(x["lots"] for x in parts)
                avg = sum(x["prem"] * x["lots"] for x in parts) / n if n else tr.get("last_p") or 0.0
                for L in state.get("_log", []):
                    if L["index"] == name and L["time"] == tr["time"] and L["side"] == side and not L.get("exit"):
                        L.update(exit=hm, exit_prem=round(avg, 2), exit_why="✋ CLOSED IN KITE", parts=parts, peak=tr.get("peak"),
                                 exit_pnl=round((avg / tr["prem"] - 1) * 100, 1) if tr["prem"] else 0.0)
                print(f"[{hm}] {name} {side} {tr['opt']}: no position left in Kite — trade closed")
                continue
            for L in state.get("_log", []):
                if L["index"] == name and L["time"] == tr["time"] and L["side"] == side and not L.get("exit"):
                    L["no_order"] = True
            print(f"[{hm}] {name} {side} {tr['opt']}: not bought — dropped, next alert can trade")


def fast_exits(kite: KiteConnect, e: dict, state: dict, lots_of: dict, hm: str, topic: str, save, until: float,
               dry: bool = False, paper: bool = False) -> None:
    """Between two scans: the live premium of every held option each OITR_FAST_SEC s → −25 %, half at +BOOK %,
    profit lock. Index stops and OI exits stay on the minute scan. Stops at `until`, before the next cron run."""
    sec, errs = max(2.0, cfg(e, "OITR_FAST_SEC", 4)), 0
    while time.time() + sec < until:
        held = [(n, side, tr) for n in lots_of for side, tr in state.get(n, {}).get("open", {}).items()
                if paper or (tr.get("pos") or {}).get("qty", 0) > 0]
        if not held and (paper or not state.get("_pending_sells")):
            return
        time.sleep(sec)
        try:
            q = kite.ltp([f"{tr['ex']}:{tr['ts']}" for _, _, tr in held] + [INDEX[n][1] for n in lots_of])
        except Exception as ex_:
            errs += 1
            if errs in (1, 5):
                print(f"[{hm}] fast exits: price check failed ({errs}) — {ex_!r}")
            continue
        evs: dict = {n: [] for n in lots_of}
        for name, side, tr in held:
            p = float((q.get(f"{tr['ex']}:{tr['ts']}") or {}).get("last_price") or 0)
            spot = float((q.get(INDEX[name][1]) or {}).get("last_price") or tr.get("last_spot") or tr["spot"])
            Engine(name, e, state[name], state.setdefault("_log", []), 0, False, lots_of[name]).fast(
                side, tr, hm, spot, p, evs[name])
        if not any(evs.values()) and (paper or not state.get("_pending_sells")):
            continue
        try:
            if not dry and not paper:
                do_orders(kite, e, state, evs, lots_of, hm)
        except Exception as ex_:
            print(f"[{hm}] fast exits: orders failed — {ex_!r}")
            push(topic, "⚠️ OI trend orders failed", f"{hm} {ex_!r} — check Kite positions now")
            return
        finally:
            save()
        for ev in (x for v in evs.values() for x in v):
            print(f"[{datetime.datetime.now(IST):%H:%M:%S}] fast: " + "\n".join(ev["lines"]))
            if not dry and not ev.get("quiet"):
                push(topic, ev["title"], "\n".join(ev["lines"]))


def live(a, e: dict) -> None:
    now = datetime.datetime.now(IST).replace(tzinfo=None)
    today, hm = now.date(), now.strftime("%H:%M")
    if now.weekday() < 5 and datetime.time(16, 0) <= now.time() < datetime.time(16, 30) and not a.force:
        sp = DATA / str(today) / "state.json"
        rs = json.loads(sp.read_text()) if sp.exists() else {"_report": True}
        if not rs.get("_report") and (not rs.get("_report_tries") or now.minute % 10 == 0):
            send_report(e, today, a.dry_run)
        return
    if not a.force and (now.weekday() >= 5 or not RUN_FROM <= now.time() <= RUN_TO):
        return
    names = names_of(e)
    kite = kite_of(e)
    day = DATA / str(today)
    day.mkdir(parents=True, exist_ok=True)
    lock = day / "run.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 150:
        print(f"[{hm}] previous scan still running — skipped")
        return
    lock.touch()
    try:
        _live(a, e, now, today, hm, names, kite, day)
    finally:
        lock.unlink(missing_ok=True)


def _live(a, e, now, today, hm, names, kite, day) -> None:
    topic = e.get("OITR_TOPIC") or "oi-change-alert-index"
    base_p, state_p = day / "base.json", day / "state.json"
    base_s = json.loads(base_p.read_text()) if base_p.exists() else {}
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    log = state.setdefault("_log", [])
    if not a.force and not (day / "open.ok").exists():
        # a trading day has today's minute candles; a holiday has none (the quote's timestamp is "now" on
        # holidays too, so it cannot tell). Checked until the first candle is seen, then cached for the day.
        t0 = datetime.datetime.combine(today, datetime.time(9, 15))
        try:
            bars = kite.historical_data(INDEX[names[0]][2], t0, now, "minute")
        except Exception as ex_:
            print(f"[{hm}] market check failed — {ex_!r}")
            return
        if not bars:
            print(f"[{hm}] market closed today (no index candles yet)")
            return
        (day / "open.ok").touch()
    instr = instruments(kite, today, names)
    spots = kite.quote([INDEX[n][1] for n in names])
    if not state_p.exists() and not a.dry_run:
        print(f"===== OI trend {today} ({today:%A}) =====")        # day marker for scripts/oilog.sh day <date>
    all_events, infos, nows, lots_of = {}, {}, {}, {}
    live_p: dict = {}                                    # premiums of the open trades, this scan
    if e.get("OITR_AUTO_TRADE", "0") == "1" and not a.dry_run:
        try:
            for title, lines in sync_manual(kite, state, names, hm,
                                            {n: float(spots[INDEX[n][1]]["last_price"]) for n in names}):
                print("\n".join(lines))
                push(topic, title, "\n".join(lines))
        except Exception as ex_:
            print(f"[{hm}] position check failed — {ex_!r}")
    for name in names:
        try:
            ex = INDEX[name][0]
            all_exps = sorted(instr.get(name, {}))
            used = use_expiries(all_exps, str(today), e)
            expiry = "+".join(used)                         # the set of expiries added up
            buy_exp = buy_expiry(all_exps, today)
            spot = float(spots[INDEX[name][1]]["last_price"])
            strikes = sorted({l["strike"] for l in instr[name][used[0]]})
            legs = [dict(l, exp=x) for x in used for l in instr[name][x]]
            step = min(b - a_ for a_, b in zip(strikes, strikes[1:])) if len(strikes) > 1 else 50
            st = state.setdefault(name, {})
            atm = min(strikes, key=lambda k: abs(k - spot))
            c = st.get("center")
            if c not in strikes or st.get("center_exp") != expiry or abs(strikes.index(c) - strikes.index(atm)) > 4:
                st.update(center=atm, center_exp=expiry)
            i, n = strikes.index(st["center"]), int(cfg(e, "OITR_STRIKES", 5))
            pick = set(strikes[max(0, i - n): i + n + 1])
            sel = [l for l in legs if l["strike"] in pick]
            fut = instr["_fut"].get(name)
            keys = [f"{ex}:{l['ts']}" for l in sel] + ([f"{fut['ex']}:{fut['ts']}"] if fut else [])
            q = kite.quote(keys)
            lot = sel[0]["lot"]
            lots_of[name] = int(lot)
            for l in sel:
                if l["ts"] not in base_s:
                    try:
                        base_s[l["ts"]] = prev_oi(kite, l["token"], today)
                    except Exception as ex_:
                        print(f"{l['ts']}: base OI n/a ({ex_})")
                    time.sleep(0.35)
            per, base = {}, {}
            for l in sel:
                d = q.get(f"{ex}:{l['ts']}")
                if not d or l["ts"] not in base_s:
                    continue
                add_leg(per, base, (l["strike"], l["type"]), float(d.get("oi") or 0) / lot,
                        float(d.get("volume") or 0) / lot, float(d.get("last_price") or 0),
                        float(base_s[l["ts"]]) / lot, l["exp"] == used[0])
            fq = q.get(f"{fut['ex']}:{fut['ts']}", {}) if fut else {}
            acc = None
            if e.get("OITR_LTP_CONFIRM", "0") == "1":
                ref = {(float(k.split("|")[0]), k.split("|")[1]): v for k, v in st.get("ltp_ref", {}).items()}
                acc = st.setdefault("ltp_acc", {})
                ltp_classify(per, ref, acc, st["center"], step, cfg(e, "OITR_LTP_UNWIND", 0.5))
                st["ltp_ref"] = {f"{k:g}|{t}": v for (k, t), v in ref.items()}
            row = build_row(hm, spot, per, base, st["center"], step, expiry,
                            float(fq.get("last_price") or 0), float(fq.get("oi") or 0) / lot, acc)
            p = day / f"{name}.csv"
            rows = []
            if p.exists():
                with p.open() as fh:
                    rows = [{k: (v if k in ("time", "expiry") else float(v or 0)) for k, v in r.items()}
                            for r in csv.DictReader(fh)]
            rows = [r for r in rows if r["time"] != hm] + [row]
            if not a.dry_run:
                new = not p.exists()
                with p.open("a", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
                    if new:
                        w.writeheader()
                    w.writerow({k: (round(v, 2) if isinstance(v, float) else v) for k, v in row.items()})
            prev_per = {(float(k.split("|")[0]), k.split("|")[1]): v for k, v in st.get("per", {}).items()}
            st["per"] = {f"{k:g}|{t}": v["oi"] for (k, t), v in per.items()}

            def price(side, spot_, _name=name, _buy=buy_exp, _ex=ex):
                buy = [l for l in instr[_name][_buy] if l["type"] == side]
                bk = min({l["strike"] for l in buy}, key=lambda x: abs(x - spot_))
                lg = next(l for l in buy if l["strike"] == bk)
                try:
                    qq = kite_read(lambda: kite.quote([f"{_ex}:{lg['ts']}"]), f"[{hm}] {lg['ts']} entry premium")[f"{_ex}:{lg['ts']}"]
                    pr = float(((qq.get("depth") or {}).get("sell") or [{}])[0].get("price") or qq["last_price"])
                except Exception:
                    pr = 0.0
                return f"{bk:g} {side} ({_buy})", lg["ts"], lg["token"], _ex, pr

            def price_now(tr):
                key = f"{tr['ex']}:{tr['ts']}"          # 0 would switch the premium exits off for this minute
                if key not in live_p:                   # every open trade in one request, each scan
                    ks = sorted({key} | {f"{t['ex']}:{t['ts']}" for m in names
                                         for t in state.get(m, {}).get("open", {}).values()})
                    try:
                        q_ = kite_read(lambda: kite.ltp(ks), f"[{hm}] open premiums", (1.0, 2.5, 4.0))
                        live_p.update({k: float(v["last_price"]) for k, v in q_.items()})
                    except Exception as ex_:
                        print(f"[{hm}] {tr['ts']}: ⚠️ premium n/a, premium exits wait for the next check — {ex_!r}")
                return live_p.get(key, 0.0)

            cache = {"piv": [tuple(x) for x in st["piv"]]} if st.get("piv_day") == str(today) and st.get("piv") else {}
            try:
                lv = index_levels(kite, name, today, None, cache)
                st["piv"], st["piv_day"] = cache.get("piv", []), str(today)
            except Exception as ex_:
                print(f"[{hm}] {name}: levels n/a ({ex_!r})")
                lv = [tuple(x) for x in st.get("piv", [])]
            lv = lv + prev_walls(base, spot)
            eng = Engine(name, e, st, log, step, bool(all_exps) and all_exps[0] == str(today), lot)
            evs, info, _ = eng.run(rows, per, prev_per, price, price_now, lv)
            all_events[name], infos[name], nows[name] = evs, info, row
            j = info["j"]
            print(f"[{hm}] {summary_line(name, row, info)} · {info['fut']}"
                  + (f" · {jump_text(j)}" if j else "") + f" · {flow_text(info['f'])}"
                  + (f" · blocked: {info['blocked']}" if info["blocked"] else ""))
            print("\n".join(detail_lines(name, rows, info, st, int(lot))))
        except Exception as ex_:
            print(f"[{hm}] {name}: scan failed — {ex_!r}")
    star_both(all_events, infos)
    if e.get("OITR_AUTO_TRADE", "0") == "1" and not a.dry_run:
        try:
            do_orders(kite, e, state, all_events, lots_of, hm)
        except Exception as ex_:
            print(f"[{hm}] orders failed — {ex_!r}")
            push(topic, "⚠️ OI trend orders failed", f"{hm} {ex_!r} — check Kite positions now")
    for name, evs in all_events.items():
        for ev in evs:
            print("\n".join(ev["lines"]))
            if not a.dry_run and not ev.get("quiet"):
                push(topic, ev["title"], "\n".join(ev["lines"]))
    every = cfg(e, "OITR_SUMMARY_MIN", 60)
    for name, info in infos.items():
        st = state[name]
        if every and not a.dry_run and "09:30" <= hm <= "15:00" and \
                (not st.get("summary_at") or mins(st["summary_at"], hm) >= every):
            body = summary_line(name, nows[name], info) + "\n" + flow_text(info["f"])
            if info["fut"]:
                body += "\n" + info["fut"]
            if info["res"] and info["sup"]:
                body += f"\nresistance {info['res']:g} · support {info['sup']:g}"
            if st.get("open"):
                body += "\nopen: " + ", ".join(f"{s} {t['opt']} from {t['time']}" for s, t in st["open"].items())
            push(topic, f"{name} OI trend {hm}", body, "default")
            st["summary_at"] = hm
    if not a.dry_run:
        base_p.write_text(json.dumps(base_s))
        state_p.write_text(json.dumps(state))
        if cfg(e, "OITR_FAST_SEC", 0):                     # paper trades too, so they show what real ones would do
            start = now.replace(second=0, microsecond=0, tzinfo=IST).timestamp()
            try:
                fast_exits(kite, e, state, lots_of, hm, topic, lambda: state_p.write_text(json.dumps(state)), start + 48,
                           paper=e.get("OITR_AUTO_TRADE", "0") != "1")
            except Exception as ex_:
                print(f"[{hm}] fast exits failed — {ex_!r}")


def write_csv(p: pathlib.Path, rows: list[dict]) -> None:
    if rows:
        with p.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


# ───────────────────────── replay ─────────────────────────

def replay(e: dict, day_s: str) -> None:
    """Rerun a past day minute by minute from Kite minute candles with OI, with the live rules (jump, flow,
    filters, exits, scorecard). Only contracts still listed (not expired) can be replayed. Prints only."""
    day = datetime.date.fromisoformat(day_s)
    kite, names = kite_of(e), names_of(e)
    t0, t1 = datetime.datetime.combine(day, datetime.time(9, 15)), datetime.datetime.combine(day, datetime.time(15, 30))
    instr = instruments(kite, datetime.date.today(), names)
    n = int(cfg(e, "OITR_STRIKES", 5))
    data = {}
    for name in names:
        used = use_expiries(list(instr.get(name, {})), day_s, e)
        if not used:
            print(f"{name}: that day's expiries are no longer listed — pick a day of a live expiry")
            continue
        expiry = "+".join(used)
        spot = {c["date"].strftime("%H:%M"): c["close"] for c in kite.historical_data(INDEX[name][2], t0, t1, "minute")}
        if not spot:
            print(f"{name}: no index data for {day}")
            continue
        legs = [dict(l, exp=x) for x in used for l in instr[name][x]]
        strikes = sorted({l["strike"] for l in instr[name][used[0]]})
        step = min(b - a for a, b in zip(strikes, strikes[1:]))
        center = min(strikes, key=lambda k: abs(k - next(iter(spot.values()))))
        i = strikes.index(center)
        pick = set(strikes[max(0, i - n): i + n + 1])
        lot = legs[0]["lot"]
        opt, base = {}, {}
        print(f"{name}: loading {sum(1 for l in legs if l['strike'] in pick)} contracts ({expiry})…")
        for l in legs:
            if l["strike"] not in pick:
                continue
            key = (l["strike"], l["type"], l["exp"])
            base[key] = prev_oi(kite, l["token"], day) / lot
            opt[key] = ({c["date"].strftime("%H:%M"): c for c in
                         kite.historical_data(l["token"], t0, t1, "minute", oi=True)}, l)
            time.sleep(0.35)
        fut = instr["_fut"].get(name)
        fbars = {}
        if fut:
            fbars = {c["date"].strftime("%H:%M"): c for c in kite.historical_data(fut["token"], t0, t1, "minute", oi=True)}
        be = buy_expiry(list(instr.get(name, {})), day)
        data[name] = dict(expiry=expiry, first=used[0], buy=be if be in used else used[-1], spot=spot, step=step, center=center, lot=lot, opt=opt, base=base,
                          fbars=fbars, rows=[], cum={}, prev_per={}, ltp_ref={}, ltp_acc={})
    if not data:
        return
    state, log, all_lines = {}, [], []
    engines = {nm: Engine(nm, e, state.setdefault(nm, {}), log, d["step"], False, d["lot"])
               for nm, d in data.items()}
    for nm, d in data.items():
        print(f"{nm} {day} expiry {d['expiry']} strikes {min(x[0] for x in d['opt']):g}–{max(x[0] for x in d['opt']):g}")
    minutes = sorted(set().union(*[d["spot"].keys() for d in data.values()]))
    last_fut = {nm: (0.0, 0.0) for nm in data}
    for hm in minutes:
        all_events, infos = {}, {}
        for nm, d in data.items():
            if hm not in d["spot"]:
                continue
            per, base = {}, {}
            for key, (m, l) in d["opt"].items():
                c = d["cum"].setdefault(key, {"oi": None, "vol": 0.0, "ltp": 0.0})
                if hm in m:
                    c["oi"] = m[hm]["oi"] / d["lot"]
                    c["vol"] += m[hm]["volume"] / d["lot"]
                    c["ltp"] = m[hm]["close"]
                if c["oi"] is not None:
                    add_leg(per, base, key[:2], c["oi"], c["vol"], c["ltp"], d["base"][key], key[2] == d["first"])
            if not per:
                continue
            if hm in d["fbars"]:
                last_fut[nm] = (d["fbars"][hm]["close"], d["fbars"][hm]["oi"] / d["lot"])
            acc = None
            if e.get("OITR_LTP_CONFIRM", "0") == "1":
                acc = d["ltp_acc"]
                ltp_classify(per, d["ltp_ref"], acc, d["center"], d["step"], cfg(e, "OITR_LTP_UNWIND", 0.5))
            row = build_row(hm, d["spot"][hm], per, base, d["center"], d["step"], d["expiry"], *last_fut[nm], acc)
            d["rows"].append(row)

            def price(side, spot_, _d=d):
                k = min({kk for kk, t, x in _d["opt"] if t == side and x == _d["buy"]}, key=lambda v: abs(v - spot_))
                key = (k, side, _d["buy"])
                return (f"{k:g} {side} ({_d['buy']})", _d["opt"][key][1]["ts"], 0, "", _d["cum"][key]["ltp"])

            def price_now(tr, _d=d):
                for key, (m, l) in _d["opt"].items():
                    if l["ts"] == tr["ts"]:
                        return _d["cum"][key]["ltp"]
                return 0.0

            try:
                lv = index_levels(kite, nm, day,
                                  datetime.datetime.combine(day, datetime.datetime.strptime(hm, "%H:%M").time()),
                                  d.setdefault("lvcache", {}))
            except Exception as ex_:
                if not d.get("lv_err"):
                    print(f"{nm}: levels n/a ({ex_!r}) — OI walls only")
                d["lv_err"] = True
                lv = []
            lv = lv + prev_walls(base, d["spot"][hm])
            evs, info, _ = engines[nm].run(d["rows"], per, d["prev_per"], price, price_now, lv)
            d["prev_per"] = {k: v["oi"] for k, v in per.items()}
            jj = info["j"]
            if jj and "09:30" <= hm <= "15:00":
                dg = d.setdefault("diag", [0, 0, 0, 0, 0])
                dg[0] += 1
                if jj["x"] >= cfg(e, "OITR_JUMP_X", 3):
                    dg[1] += 1
                    if jj["vx"] >= cfg(e, "OITR_JUMP_VOL", 2):
                        dg[2] += 1
                        if jj["blocked"] != "index not following":
                            dg[3] += 1
                            if not jj["blocked"]:
                                dg[4] += 1
            all_events[nm], infos[nm] = evs, info
        star_both(all_events, infos)
        for nm, evs in all_events.items():
            for ev in evs:
                txt = f"{hm} {ev['title']}\n    " + "\n    ".join(ev["lines"][1:-1])
                print(txt)
                all_lines.append(txt)

    def bars_of(L):
        for d in data.values():
            for _key, (m, l) in d["opt"].items():
                if l["ts"] == L["ts"]:
                    return [(hm, c["high"], c["low"], c["close"]) for hm, c in sorted(m.items()) if hm >= L["time"]]
        return []
    for nm, d in data.items():
        if d["rows"]:
            r = d["rows"][-1]
            print(f"{nm} close {r['spot']:.1f} · day high {max(d['spot'].values()):.1f} low {min(d['spot'].values()):.1f}"
                  f" · end CE chg {lakh(r['ce_chg'])} PE chg {lakh(r['pe_chg'])} lots · {bias(r['ce_chg'], r['pe_chg'])[0]}")
    for nm, d in data.items():
        g = d.get("diag")
        if g:
            print(f"{nm} jump check, minutes 09:30–15:00: {g[0]} · gap ≥ {cfg(e, 'OITR_JUMP_X', 3):g}× normal {g[1]} · "
                  f"+ volume ≥ {cfg(e, 'OITR_JUMP_VOL', 2):g}× {g[2]} · + index agrees {g[3]} · + premium rising {g[4]}")
    text, _ = scorecard(kite, log, day, minute_data=bars_of)
    print("\nSCORECARD\n" + text)
    ranges = {nm: (max(d["spot"].values()), min(d["spot"].values()), list(d["spot"].values())[-1])
              for nm, d in data.items() if d["spot"]}
    print("\n" + day_report(log, day, ranges))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="run outside market hours")
    ap.add_argument("--dry-run", action="store_true", help="print only: no push, no files")
    ap.add_argument("--test-push", action="store_true")
    ap.add_argument("--replay", metavar="YYYY-MM-DD", help="rerun a past day from Kite minute OI, print alerts")
    ap.add_argument("--scorecard", action="store_true", help="push today's scorecard now")
    ap.add_argument("--report", nargs="?", const="today", metavar="YYYY-MM-DD",
                    help="push the day report now (default today)")
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE",
                    help="override .env settings for this run, e.g. --set OITR_REENTRY=0 OITR_FRESH_MIN=0")
    a = ap.parse_args()
    e = env()
    for kv in a.set:
        k, _, v = kv.partition("=")
        e[k.strip()] = v.strip()
        print(f"setting {k.strip()}={v.strip()}")
    if a.replay:
        replay(e, a.replay)
        return
    if a.test_push:
        push(e.get("OITR_TOPIC") or "oi-change-alert-index", "OI trend bot — test",
             "Test push from oi_trend_bot.py — alerts only, no orders.")
        print("test push sent")
        return
    if a.report:
        d_ = datetime.datetime.now(IST).date() if a.report == "today" else datetime.date.fromisoformat(a.report)
        send_report(e, d_, a.dry_run)
        return
    if a.scorecard:
        today = datetime.datetime.now(IST).date()
        sp = DATA / str(today) / "state.json"
        log = json.loads(sp.read_text()).get("_log", []) if sp.exists() else []
        text, rows = scorecard(kite_of(e), log, today)
        print(text)
        push(e.get("OITR_TOPIC") or "oi-change-alert-index", f"OI trend scorecard {today}", text, "default")
        write_csv(DATA / str(today) / "scorecard.csv", rows)
        return
    live(a, e)


if __name__ == "__main__":
    main()
