"""
Index OI-trend bot — "Trending OI" style (change in OI since yesterday's close, CE vs PE, on the strikes
around ATM of the nearest expiry), every minute, ntfy alerts only. It NEVER places orders.

Each scan, per index (OITR_SYMBOLS, default NIFTY,SENSEX):
  strikes   ATM ± OITR_STRIKES (5) of the nearest expiry (NIFTY step 50, SENSEX 100, BANKNIFTY 100)
  CE chg    Σ (OI now − OI at yesterday's close) of those calls; PE chg the same for puts (in lots)
  Diff %    (PE chg − CE chg) / (|PE chg| + |CE chg|) — the day's bias: ≥ +20 % BULLISH, ≤ −20 % BEARISH
  COI PCR   PE chg ÷ CE chg      PCR  Σ PE OI ÷ Σ CE OI      Vol PCR  Σ PE volume ÷ Σ CE volume

⚡ JUMP (1 minute, the fast alert): the gap PE chg − CE chg moves ≥ OITR_JUMP_X (3)× its normal minute move
  of the day, option volume that minute ≥ OITR_JUMP_VOL (2)× the day's average, index moving the same way.
  Tag STRONG (15-min flow + day agree) / EARLY (flow not yet) / AGAINST DAY. Same side again after
  OITR_JUMP_COOLDOWN (10) min.
Signal = the last OITR_WINDOW (15) minutes of FLOW, confirmed by price:
  BUY CE    puts added − calls added ≥ OITR_MIN_FLOW (0.5) % of the strikes' total OI, puts at least
            OITR_RATIO (2)× calls (or calls falling = short covering), and the index UP in those minutes
  BUY PE    the mirror (call writing beating put writing, index DOWN)
  STRONG    the day's bias agrees · COUNTER-TREND = against it (smaller size, quicker target)
  One alert per side; the same side again only after OITR_COOLDOWN (45) min; the other side any time.
  Each alert: ATM option (next week's on expiry day) with its premium, stop / target from the OI walls,
  what changed since the last scan, and a suggestion. A summary push every OITR_SUMMARY_MIN (60) min.

Settings (.env, all optional): OITR_TOPIC (oi-change-alert-index), OITR_SYMBOLS, OITR_STRIKES, OITR_WINDOW,
  OITR_MIN_FLOW, OITR_RATIO, OITR_COOLDOWN, OITR_SUMMARY_MIN, OITR_FROM (0930), OITR_UNTIL (1500)
Data: data/oitrend/<date>/<SYM>.csv (one row a scan), base.json (yesterday's OI), state.json (alerts).

Cron (UTC; the script itself runs only 09:16–15:25 IST on trading days):
  * 3-10 * * 1-5 cd /root/stockAnalyser && /root/venv/bin/python scripts/oi_trend_bot.py >> oi_trend.log 2>&1
Manual: python scripts/oi_trend_bot.py --force --dry-run     (scan now, print, no push)
        python scripts/oi_trend_bot.py --test-push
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
INDEX = {  # name: (exchange of options, spot key, strike step)
    "NIFTY": ("NFO", "NSE:NIFTY 50", 50),
    "BANKNIFTY": ("NFO", "NSE:NIFTY BANK", 100),
    "SENSEX": ("BFO", "BSE:SENSEX", 100),
}
FIELDS = ["time", "spot", "ce_chg", "pe_chg", "ce_oi", "pe_oi", "ce_vol", "pe_vol", "atm", "expiry"]


def env() -> dict:
    e = {}
    for p in (ROOT / ".env", ROOT / ".env.local"):
        if p.exists():
            for line in p.read_text().splitlines():
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    e[k.strip()] = v.strip().strip('"').strip("'")
    return e


def push(topic: str, title: str, body: str, prio: str = "high") -> None:
    try:
        requests.post(f"https://ntfy.sh/{topic}", data=body.encode(),
                      headers={"Title": title.encode(), "Priority": prio, "Tags": "bar_chart"}, timeout=10)
    except Exception as ex:
        print(f"push failed: {ex}")


def lakh(lots: float) -> str:
    """Lots in a short Indian style: 12,345 / 1.23 L."""
    return f"{lots / 1e5:+.2f} L" if abs(lots) >= 1e5 else f"{lots:+,.0f}"


def instruments(kite: KiteConnect, today: datetime.date, names: list[str]) -> dict:
    """{name: {expiry: [{strike, type, ts, token, lot}, ...]}} for the next 2 expiries, cached per day."""
    p = DATA / f"instr_{today}.json"
    if p.exists():
        d = json.loads(p.read_text())
        if all(n in d for n in names):
            return d
    out: dict = {}
    for ex in sorted({INDEX[n][0] for n in names}):
        for r in kite.instruments(ex):
            n = r["name"]
            if n in names and r["instrument_type"] in ("CE", "PE") and r["expiry"] >= today:
                out.setdefault(n, {}).setdefault(str(r["expiry"]), []).append(
                    {"strike": float(r["strike"]), "type": r["instrument_type"], "ts": r["tradingsymbol"],
                     "token": int(r["instrument_token"]), "lot": int(r["lot_size"] or 1)})
    for n in out:
        keep = sorted(out[n])[:2]
        out[n] = {x: out[n][x] for x in keep}
    DATA.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out))
    for old in DATA.glob("instr_*.json"):
        if old != p:
            old.unlink()
    return out


def prev_oi(kite: KiteConnect, token: int, today: datetime.date) -> float | None:
    """The contract's OI at the last close before today (daily candle with OI)."""
    rows = kite.historical_data(token, datetime.datetime.combine(today - datetime.timedelta(days=10),
                                                                 datetime.time(9, 15)),
                                datetime.datetime.combine(today - datetime.timedelta(days=1), datetime.time(15, 30)),
                                "day", oi=True)
    return float(rows[-1]["oi"]) if rows else None


def load_rows(p: pathlib.Path) -> list[dict]:
    if not p.exists():
        return []
    with p.open() as fh:
        return [{k: (v if k in ("time", "expiry") else float(v)) for k, v in r.items()} for r in csv.DictReader(fh)]


def bias(ce: float, pe: float) -> tuple[str, float]:
    tot = abs(ce) + abs(pe)
    d = (pe - ce) / tot * 100 if tot else 0.0
    return ("BULLISH" if d >= 20 else "BEARISH" if d <= -20 else "NEUTRAL"), d


def coi_pcr(ce: float, pe: float) -> str:
    return f"{pe / ce:.2f}" if ce > 0 else ("∞" if pe > 0 else "n/a")


def scan_index(kite, e, name, today, now, instr, base, quotes_cache, st: dict) -> dict | None:
    ex, spot_key, step = INDEX[name]
    exps = sorted(instr.get(name, {}))
    if not exps:
        print(f"{name}: no options found")
        return None
    expiry = exps[0]
    buy_exp = exps[1] if expiry == str(today) and len(exps) > 1 else expiry   # expiry day → buy next week
    spot = float(quotes_cache[spot_key]["last_price"])
    n = int(e.get("OITR_STRIKES") or 5)
    legs = instr[name][expiry]
    strikes = sorted({l["strike"] for l in legs})
    atm = min(strikes, key=lambda k: abs(k - spot))
    # one strike set for the day (so a small index move does not swap strikes and fake a flow);
    # re-centre only after a 3-strike move — the flow then restarts once the window refills
    c = st.get("center")
    if c not in strikes or st.get("center_exp") != expiry or abs(strikes.index(c) - strikes.index(atm)) > 3:
        st.update(center=atm, center_exp=expiry)
    i = strikes.index(st["center"])
    pick = set(strikes[max(0, i - n): i + n + 1])
    sel = [l for l in legs if l["strike"] in pick]
    q = kite.quote([f"{ex}:{l['ts']}" for l in sel])
    missing = [l for l in sel if l["ts"] not in base]
    for l in missing:                                  # yesterday's OI, fetched once per contract per day
        try:
            v = prev_oi(kite, l["token"], today)
            base[l["ts"]] = v if v is not None else 0.0
        except Exception as ex_:
            print(f"{l['ts']}: base OI n/a ({ex_})")
        time.sleep(0.35)
    lot = sel[0]["lot"] if sel else 1
    agg = {"CE": [0.0, 0.0, 0.0], "PE": [0.0, 0.0, 0.0]}   # chg, oi, volume (lots)
    per: dict = {}
    for l in sel:
        d = q.get(f"{ex}:{l['ts']}")
        if not d or l["ts"] not in base:
            continue
        oi, b = float(d.get("oi") or 0), float(base[l["ts"]] or 0)
        a = agg[l["type"]]
        a[0] += (oi - b) / lot
        a[1] += oi / lot
        a[2] += float(d.get("volume") or 0) / lot
        per[(l["strike"], l["type"])] = {"chg": (oi - b) / lot, "oi": oi / lot,
                                         "ltp": float(d.get("last_price") or 0)}
    row = {"time": now.strftime("%H:%M"), "spot": spot, "ce_chg": agg["CE"][0], "pe_chg": agg["PE"][0],
           "ce_oi": agg["CE"][1], "pe_oi": agg["PE"][1], "ce_vol": agg["CE"][2], "pe_vol": agg["PE"][2],
           "atm": st["center"], "expiry": expiry}
    return {"row": row, "per": per, "atm": atm, "expiry": expiry, "buy_exp": buy_exp, "ex": ex, "step": step}


def pick_option(kite, instr, name, s, side, spot) -> tuple[str, float]:
    """ATM option of the buy expiry (next week's on expiry day) and its ask price."""
    buy = [l for l in instr[name][s["buy_exp"]] if l["type"] == side]
    if not buy:
        return f"{s['atm']:g} {side}", 0.0
    bk = min({l["strike"] for l in buy}, key=lambda x: abs(x - spot))
    ts = next(l["ts"] for l in buy if l["strike"] == bk)
    try:
        q = kite.quote([f"{s['ex']}:{ts}"])[f"{s['ex']}:{ts}"]
        prem = float(((q.get("depth") or {}).get("sell") or [{}])[0].get("price") or q["last_price"])
    except Exception:
        prem = 0.0
    return f"{bk:g} {side} ({s['buy_exp']})", prem


def walls(per: dict, spot: float) -> tuple[float | None, float | None]:
    """Resistance = the strike at/above spot with the most CE OI added; support = at/below with most PE added."""
    ce = [(v["chg"], k) for (k, t), v in per.items() if t == "CE" and k >= spot]
    pe = [(v["chg"], k) for (k, t), v in per.items() if t == "PE" and k <= spot]
    return (max(ce)[1] if ce else None), (max(pe)[1] if pe else None)


def decide(rows: list[dict], e: dict) -> dict:
    """Bias of the day + the last-window flow → signal (None / CE / PE) and the numbers behind it."""
    now = rows[-1]
    win = int(e.get("OITR_WINDOW") or 15)
    t_now = datetime.datetime.strptime(now["time"], "%H:%M")
    past = None
    for r in rows[:-1]:
        if r["atm"] == now["atm"] and r["expiry"] == now["expiry"] and t_now - datetime.datetime.strptime(r["time"], "%H:%M") >= datetime.timedelta(minutes=win):
            past = r
    b, dpct = bias(now["ce_chg"], now["pe_chg"])
    out = {"bias": b, "diff_pct": dpct, "signal": None, "past": past, "win": win}
    if past is None or past["expiry"] != now["expiry"]:
        return out
    d_ce, d_pe = now["ce_chg"] - past["ce_chg"], now["pe_chg"] - past["pe_chg"]
    d_spot = now["spot"] - past["spot"]
    min_flow = (now["ce_oi"] + now["pe_oi"]) * float(e.get("OITR_MIN_FLOW") or 0.5) / 100
    ratio = float(e.get("OITR_RATIO") or 2)
    out.update(d_ce=d_ce, d_pe=d_pe, d_spot=d_spot, min_flow=min_flow)
    bull = d_pe - d_ce >= min_flow and (d_ce <= 0 or d_pe >= ratio * d_ce)
    bear = d_ce - d_pe >= min_flow and (d_pe <= 0 or d_ce >= ratio * d_pe)
    if bull and d_spot > 0:
        out["signal"] = "CE"
    elif bear and d_spot < 0:
        out["signal"] = "PE"
    elif bull or bear:
        out["unconfirmed"] = "CE" if bull else "PE"
    if out["signal"]:
        out["strength"] = ("STRONG" if (out["signal"] == "CE") == (b == "BULLISH") and b != "NEUTRAL"
                           else "COUNTER-TREND" if b != "NEUTRAL" else "NEUTRAL DAY")
        window = [r["spot"] for r in rows if r["time"] >= past["time"]]
        out["swing"] = min(window) if out["signal"] == "CE" else max(window)
    return out


def jump(rows: list[dict], e: dict) -> dict | None:
    """1-minute jump: the gap (PE chg − CE chg) moves ≥ OITR_JUMP_X (3)× its normal minute move of the day,
    option volume that minute ≥ OITR_JUMP_VOL (2)× the day's average minute, and the index moves the same way.
    Gap up (puts written / calls covered) + index up → CE;  gap down + index down → PE."""
    now = rows[-1]
    same = [r for r in rows if r["atm"] == now["atm"] and r["expiry"] == now["expiry"]]
    if len(same) < 12:
        return None
    prev = same[-2]
    gap = (datetime.datetime.strptime(now["time"], "%H:%M") - datetime.datetime.strptime(prev["time"], "%H:%M"))
    if gap > datetime.timedelta(minutes=3):
        return None

    def g(r):
        return r["pe_chg"] - r["ce_chg"]

    def v(r):
        return r["ce_vol"] + r["pe_vol"]
    hist = same[3:-1]                                       # skip the opening minutes' noise
    moves = [abs(g(b) - g(a)) for a, b in zip(hist, hist[1:])]
    vols = [v(b) - v(a) for a, b in zip(hist, hist[1:])]
    if len(moves) < 8:
        return None
    norm, vavg = sum(moves) / len(moves), sum(vols) / len(vols)
    dg, dv, ds = g(now) - g(prev), v(now) - v(prev), now["spot"] - prev["spot"]
    x, vx = (abs(dg) / norm if norm else 0), (dv / vavg if vavg > 0 else 0)
    out = {"dg": dg, "x": x, "vx": vx, "ds": ds, "dce": now["ce_chg"] - prev["ce_chg"],
           "dpe": now["pe_chg"] - prev["pe_chg"], "signal": None}
    if x >= float(e.get("OITR_JUMP_X") or 3) and vx >= float(e.get("OITR_JUMP_VOL") or 2):
        if dg > 0 and ds > 0:
            out["signal"] = "CE"
        elif dg < 0 and ds < 0:
            out["signal"] = "PE"
        recent = [r["spot"] for r in same[-4:]]
        out["swing"] = min(recent) if dg > 0 else max(recent)
    return out


def jump_text(j: dict) -> str:
    return (f"1-min jump: gap {lakh(j['dg'])} lots ({j['x']:.1f}× normal) · calls {lakh(j['dce'])} · "
            f"puts {lakh(j['dpe'])} · volume {j['vx']:.1f}× avg · index {j['ds']:+.1f}")


def flow_text(d: dict) -> str:
    if "d_ce" not in d:
        return "flow: building history"
    return (f"last {d['win']} min: calls {lakh(d['d_ce'])} · puts {lakh(d['d_pe'])} lots · "
            f"index {d['d_spot']:+.1f}")


def suggestion(d: dict, rows: list[dict]) -> str:
    """One plain line from the last scans."""
    now = rows[-1]
    prev = rows[-2] if len(rows) > 1 else None
    tips = []
    if prev:
        p_now = now["pe_chg"] / now["ce_chg"] if now["ce_chg"] > 0 else None
        p_prev = prev["pe_chg"] / prev["ce_chg"] if prev["ce_chg"] > 0 else None
        if p_now is not None and p_prev is not None and abs(p_now - p_prev) >= 0.02:
            tips.append(f"COI PCR {p_prev:.2f} → {p_now:.2f} ({'puts gaining' if p_now > p_prev else 'calls gaining'})")
    sig = d.get("signal")
    if sig == "CE":
        tips.append("put writers are building a floor and the index is rising — CE buy is with the flow"
                    if d["strength"] != "COUNTER-TREND" else
                    "day is still call-heavy: this is a bounce — small size, book quickly near resistance")
    elif sig == "PE":
        tips.append("call writers are adding and the index is falling — PE buy is with the flow"
                    if d["strength"] != "COUNTER-TREND" else
                    "day is still put-heavy: this is a dip — small size, book quickly near support")
    elif d.get("unconfirmed"):
        tips.append(f"OI flow favours {d['unconfirmed']} but price is not following yet — wait for the index "
                    f"to move {'up' if d['unconfirmed'] == 'CE' else 'down'}")
    elif d["bias"] == "NEUTRAL":
        tips.append("both sides writing about equally — range day, no buy")
    else:
        tips.append(f"day is {d['bias']} but the last {d['win']} min show no fresh flow — no new entry, "
                    f"hold existing {'PE' if d['bias'] == 'BEARISH' else 'CE'} only")
    return " · ".join(tips)


def replay(e: dict, day_s: str) -> None:
    """Rebuild a past day minute by minute from Kite minute candles with OI (only contracts still listed,
    i.e. not yet expired) and print the alerts the bot would have sent. No push, no files."""
    day = datetime.date.fromisoformat(day_s)
    kite = KiteConnect(e.get("KITE_API_KEY", ""))
    kite.set_access_token(e.get("KITE_ACCESS_TOKEN", ""))
    names = [x.strip().upper() for x in (e.get("OITR_SYMBOLS") or "NIFTY,SENSEX").split(",")
             if x.strip().upper() in INDEX]
    n = int(e.get("OITR_STRIKES") or 5)
    t0, t1 = datetime.datetime.combine(day, datetime.time(9, 15)), datetime.datetime.combine(day, datetime.time(15, 30))
    spot_tok = {"NIFTY": 256265, "BANKNIFTY": 260105, "SENSEX": 265}
    instr = instruments(kite, datetime.date.today(), names)
    for name in names:
        exps = [x for x in sorted(instr.get(name, {})) if x >= day_s]
        if not exps:
            print(f"{name}: that day's expiry is no longer listed — pick a day of a live expiry")
            continue
        expiry = exps[0]
        spot = {c["date"].strftime("%H:%M"): c["close"]
                for c in kite.historical_data(spot_tok[name], t0, t1, "minute")}
        first = next(iter(spot.values()))
        legs = instr[name][expiry]
        strikes = sorted({l["strike"] for l in legs})
        atm = min(strikes, key=lambda k: abs(k - first))
        i = strikes.index(atm)
        pick = set(strikes[max(0, i - n): i + n + 1])
        oi: dict = {}
        base = {}
        for l in legs:
            if l["strike"] not in pick:
                continue
            base[l["ts"]] = prev_oi(kite, l["token"], day) or 0.0
            oi[l["ts"]] = ({c["date"].strftime("%H:%M"): (c["oi"], c["volume"])
                            for c in kite.historical_data(l["token"], t0, t1, "minute", oi=True)}, l)
            time.sleep(0.35)
        rows, last, at, jl, jat = [], None, None, None, None
        lot = legs[0]["lot"]
        cool = int(e.get("OITR_COOLDOWN") or 45)
        from_hm = (e.get("OITR_FROM") or "0930").replace(":", "")
        until_hm = (e.get("OITR_UNTIL") or "1500").replace(":", "")
        cum = {}
        print(f"{name} {day} expiry {expiry} strikes {min(pick):g}–{max(pick):g}")
        for hm in sorted(spot):
            agg = {"CE": [0.0, 0.0, 0.0], "PE": [0.0, 0.0, 0.0]}
            for ts, (m, l) in oi.items():
                if hm in m:
                    cum.setdefault(ts, [0.0, 0.0])
                    cum[ts][0] = m[hm][0]
                    cum[ts][1] += m[hm][1]
                if ts in cum:
                    a = agg[l["type"]]
                    a[0] += (cum[ts][0] - base[ts]) / lot
                    a[1] += cum[ts][0] / lot
                    a[2] += cum[ts][1] / lot
            if not agg["CE"][1]:
                continue
            rows.append({"time": hm, "spot": spot[hm], "ce_chg": agg["CE"][0], "pe_chg": agg["PE"][0],
                         "ce_oi": agg["CE"][1], "pe_oi": agg["PE"][1], "ce_vol": agg["CE"][2],
                         "pe_vol": agg["PE"][2], "atm": atm, "expiry": expiry})
            d = decide(rows, e)
            j = jump(rows, e)
            if j and j["signal"] and from_hm <= hm.replace(":", "") <= until_hm and \
                    (j["signal"] != jl or (datetime.datetime.strptime(hm, "%H:%M") -
                                           datetime.datetime.strptime(jat, "%H:%M")).seconds // 60 >= 10):
                print(f"  {hm} ⚡ BUY {j['signal']} spot {spot[hm]:.1f} · {jump_text(j)} · day {d['bias']}")
                jl, jat = j["signal"], hm
            sig = d["signal"]
            mins = (datetime.datetime.strptime(hm, "%H:%M") - datetime.datetime.strptime(at, "%H:%M")).seconds // 60 \
                if at else 999
            if sig and from_hm <= hm.replace(":", "") <= until_hm and (sig != last or mins >= cool):
                print(f"  {hm} BUY {sig} [{d['strength']}] spot {spot[hm]:.1f} · {flow_text(d)} · "
                      f"day {d['bias']} {d['diff_pct']:+.0f}% · stop {d['swing']:.0f}")
                last, at = sig, hm
        fut = list(spot.items())
        print(f"  close {fut[-1][1]:.1f} · day high {max(spot.values()):.1f} low {min(spot.values()):.1f}")
        if rows:
            r = rows[-1]
            print(f"  end of day: CE chg {lakh(r['ce_chg'])} PE chg {lakh(r['pe_chg'])} lots · "
                  f"{bias(r['ce_chg'], r['pe_chg'])[0]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="run outside market hours")
    ap.add_argument("--dry-run", action="store_true", help="print only: no push, no state")
    ap.add_argument("--test-push", action="store_true")
    ap.add_argument("--replay", metavar="YYYY-MM-DD", help="rerun a past day from Kite minute OI, print signals")
    a = ap.parse_args()
    e = env()
    topic = e.get("OITR_TOPIC") or "oi-change-alert-index"
    if a.replay:
        replay(e, a.replay)
        return
    if a.test_push:
        push(topic, "OI trend bot — test", "Test push from oi_trend_bot.py — alerts only, no orders.")
        print("test push sent to", topic)
        return
    now = datetime.datetime.now(IST).replace(tzinfo=None)
    today = now.date()
    if not a.force and (now.weekday() >= 5 or not RUN_FROM <= now.time() <= RUN_TO):
        return
    names = [x.strip().upper() for x in (e.get("OITR_SYMBOLS") or "NIFTY,SENSEX").split(",")
             if x.strip().upper() in INDEX]
    kite = KiteConnect(e.get("KITE_API_KEY", ""))
    kite.set_access_token(e.get("KITE_ACCESS_TOKEN", ""))
    spots = kite.quote([INDEX[n][1] for n in names])
    traded = [v.get("last_trade_time") or v.get("timestamp") for v in spots.values()]
    if not a.force and traded and all(t and t.date() < today for t in traded if hasattr(t, "date")):
        print(f"[{now:%H:%M}] market closed today")
        return
    day = DATA / str(today)
    day.mkdir(parents=True, exist_ok=True)
    base_p, state_p = day / "base.json", day / "state.json"
    base = json.loads(base_p.read_text()) if base_p.exists() else {}
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    instr = instruments(kite, today, names)
    from_hm = (e.get("OITR_FROM") or "0930").replace(":", "")
    until_hm = (e.get("OITR_UNTIL") or "1500").replace(":", "")
    cool = int(e.get("OITR_COOLDOWN") or 45)
    every = int(e.get("OITR_SUMMARY_MIN") or 60)
    hm = now.strftime("%H%M")
    for name in names:
        try:
            s = scan_index(kite, e, name, today, now, instr, base, spots, state.setdefault(name, {}))
        except Exception as ex:
            print(f"[{now:%H:%M}] {name}: scan failed — {ex}")
            continue
        if s is None:
            continue
        p = day / f"{name}.csv"
        rows = load_rows(p)
        if not a.dry_run and (not rows or rows[-1]["time"] != s["row"]["time"]):
            new = not p.exists()
            with p.open("a", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow({k: (round(v, 2) if isinstance(v, float) else v) for k, v in s["row"].items()})
        rows = rows + [s["row"]] if (not rows or rows[-1]["time"] != s["row"]["time"]) else rows[:-1] + [s["row"]]
        d = decide(rows, e)
        r = s["row"]
        res, sup = walls(s["per"], r["spot"])
        head = (f"{name} {r['spot']:.1f} · {d['bias']} (diff {d['diff_pct']:+.0f}%) · CE chg {lakh(r['ce_chg'])} · "
                f"PE chg {lakh(r['pe_chg'])} lots · COI PCR {coi_pcr(r['ce_chg'], r['pe_chg'])} · "
                f"PCR {r['pe_oi'] / r['ce_oi']:.2f} · Vol PCR {r['pe_vol'] / max(r['ce_vol'], 1):.2f}")
        print(f"[{now:%H:%M}] {head} · {flow_text(d)} · signal {d['signal'] or '-'}")
        st = state.setdefault(name, {})
        j = jump(rows, e)
        if j:
            print(f"[{now:%H:%M}] {name} {jump_text(j)} · jump {j['signal'] or '-'}")
        if j and j["signal"] and from_hm <= hm <= until_hm:
            js = j["signal"]
            jmins = ((now - datetime.datetime.fromisoformat(st["jat"])).seconds // 60) if st.get("jat") else 999
            if st.get("jlast") != js or jmins >= int(e.get("OITR_JUMP_COOLDOWN") or 10):
                flow_ok = d.get("signal") == js or (d.get("d_pe", 0) - d.get("d_ce", 0) > 0) == (js == "CE")
                day_ok = d["bias"] == ("BULLISH" if js == "CE" else "BEARISH")
                tag = "STRONG" if flow_ok and day_ok else "AGAINST DAY" if d["bias"] != "NEUTRAL" and not day_ok \
                    else "EARLY"
                opt, prem = pick_option(kite, instr, name, s, js, r["spot"])
                lines = [
                    f"⚡ BUY {js} — {name} {opt} @ ₹{prem:g}  [{tag}]",
                    f"why: {jump_text(j)}",
                    f"15-min flow: {flow_text(d)} ({'agrees' if flow_ok else 'not yet'})",
                    f"day: {d['bias']} · CE chg {lakh(r['ce_chg'])} · PE chg {lakh(r['pe_chg'])} lots · "
                    f"COI PCR {coi_pcr(r['ce_chg'], r['pe_chg'])}",
                    f"stop: index {'below' if js == 'CE' else 'above'} {j['swing']:.0f} (last 3-min "
                    f"{'low' if js == 'CE' else 'high'})" + (f" · premium −20% ₹{prem * 0.8:.1f}" if prem else ""),
                    (f"target: {'resistance' if js == 'CE' else 'support'} {(res if js == 'CE' else sup):g}"
                     if (res if js == "CE" else sup) else "target: +25–30% on the premium"),
                    "suggestion: " + ("flow and day agree — normal size" if tag == "STRONG" else
                                      "against the day's writing — small size, book fast" if tag == "AGAINST DAY"
                                      else "early: 15-min flow not confirmed yet — half size, add if the next "
                                           "minutes keep the gap moving"),
                    "alert only — no order placed",
                ]
                if a.dry_run:
                    print("\n".join(lines))
                else:
                    push(topic, f"⚡ {name} BUY {js} — OI jump", "\n".join(lines))
                    st.update(jlast=js, jat=now.isoformat())
        sig = d["signal"]
        if sig and from_hm <= hm <= until_hm:
            last = st.get("last")
            mins = ((now - datetime.datetime.fromisoformat(st["at"])).seconds // 60) if st.get("at") else 999
            if last != sig or mins >= cool:
                opt, prem = pick_option(kite, instr, name, s, sig, r["spot"])
                stop_lvl = sup if sig == "CE" else res
                tgt_lvl = res if sig == "CE" else sup
                icon = "🟢" if sig == "CE" else "🔴"
                lines = [
                    f"{icon} BUY {sig} — {name} {opt} @ ₹{prem:g}  [{d['strength']}]",
                    f"why: {flow_text(d)}",
                    f"day: {d['bias']} · CE chg {lakh(r['ce_chg'])} · PE chg {lakh(r['pe_chg'])} lots · "
                    f"COI PCR {coi_pcr(r['ce_chg'], r['pe_chg'])} · PCR {r['pe_oi'] / r['ce_oi']:.2f}",
                    f"stop: index {'below' if sig == 'CE' else 'above'} {d['swing']:.0f} "
                    f"(the last {d['win']} min {'low' if sig == 'CE' else 'high'})"
                    + (f" · OI {'support' if sig == 'CE' else 'resistance'} {stop_lvl:g}" if stop_lvl else "")
                    + (f" · premium −25% ₹{prem * 0.75:.1f}" if prem else ""),
                    f"target: {'resistance' if sig == 'CE' else 'support'} {tgt_lvl:g}" if tgt_lvl else
                    "target: +30–40% on the premium",
                    f"suggestion: {suggestion(d, rows)}",
                    "alert only — no order placed",
                ]
                if a.dry_run:
                    print("\n".join(lines))
                else:
                    push(topic, f"{name} BUY {sig} — 15-min OI flow", "\n".join(lines))
                    st.update(last=sig, at=now.isoformat())
        if every and from_hm <= hm <= until_hm and not a.dry_run:
            due = st.get("summary_at")
            if not due or (now - datetime.datetime.fromisoformat(due)).seconds >= every * 60:
                body = (f"{head}\n{flow_text(d)}\nresistance {res:g} · support {sup:g}\n"
                        if res and sup else f"{head}\n{flow_text(d)}\n")
                push(topic, f"{name} OI trend {now:%H:%M}", body + f"suggestion: {suggestion(d, rows)}", "default")
                st["summary_at"] = now.isoformat()
    if not a.dry_run:
        base_p.write_text(json.dumps(base))
        state_p.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
