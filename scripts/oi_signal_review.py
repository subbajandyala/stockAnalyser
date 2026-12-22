"""Review today's OI monitor START signals: how far each option went after the alert.

Reads today's part of oi_monitor.log (from the last [09:20] scan), finds every START line,
and pulls 1-minute Kite data for the option and the stock from the alert time to 15:30.

For each signal it prints the premium at the alert, the highest premium after it (and when),
whether the stock hit the alert's stop level first, the best premium before that stop, and
the premium at 15:15. Nothing is ordered; it only reads data.

  /root/venv/bin/python oi_signal_review.py                       # /root/stockAnalyser, today
  /root/venv/bin/python oi_signal_review.py --root /root/oimon
"""
import argparse
import datetime
import os
import re
import time

import pandas as pd
from kiteconnect import KiteConnect

START = re.compile(r"^(?:🟢|🔴) (\S+) ([\d.]+) .*START (CE|PE):.*BUY ([\d.]+) (?:CE|PE) @ ₹([\d.]+)")
SCAN = re.compile(r"^\[(\d\d:\d\d)\]")
STOP = re.compile(r"stop: stock back (below|above) ([\d.]+)")


def env(root: str) -> dict:
    out = {}
    for p in (os.path.join(root, ".env"), os.path.join(root, ".env.local")):
        if os.path.exists(p):
            for ln in open(os.path.realpath(p)):
                if "=" in ln and not ln.lstrip().startswith("#"):
                    k, v = ln.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def today_signals(log_path: str) -> list[dict]:
    lines = open(log_path, encoding="utf-8", errors="replace").read().splitlines()
    first = max((i for i, ln in enumerate(lines) if ln.startswith("[09:20]")), default=0)
    sigs, hm = [], None
    for ln in lines[first:]:
        m = SCAN.match(ln)
        if m:
            hm = m.group(1)
            continue
        m = START.match(ln)
        if m and hm:
            sigs.append({"time": hm, "name": m.group(1), "spot": float(m.group(2)), "side": m.group(3),
                         "strike": float(m.group(4)), "alert": float(m.group(5)), "stop": None, "what": ""})
            continue
        if sigs and ln.startswith("   "):
            s = sigs[-1]
            m = STOP.search(ln)
            if m:
                s["stop"] = float(m.group(2))
            t = ln.strip()
            if t.startswith("order ✗"):
                s["what"] = "order failed: " + ("no funds" if "Insufficient funds" in t
                                                else t.split("—", 1)[-1].strip()[:40])
            elif t.startswith("order"):
                s["what"] = t[:60]
            elif "no order" in t:
                s["what"] = "WATCH, no order" if "WATCH" in t else t.split("—")[0].strip(" ⏰⏱")[:30] + ", no order"
    return sigs


RULES = {}   # filled from .env in main(): the same exit settings the bot uses


def simulate(s: dict, o: pd.DataFrame, u: pd.DataFrame, today) -> tuple[float, str, str]:
    """Replay the bot's exits (screener/oi_exit.py) every 5 min after the alert, on 1-minute closes.

    Price signs only: the "OI turning" sign needs the snapshots, so take-profit-on-the-turn fires
    when both price signs agree (bounce ≥ 35 % of the move and stock back vs 10 min ago)."""
    ce, e0 = s["side"] == "CE", s["alert"]
    oc = o.set_index("date")["close"]
    uc = u.set_index("date")["close"] if not u.empty else pd.Series(dtype=float)
    t0 = datetime.datetime.combine(today, datetime.time.fromisoformat(s["time"]))
    exit_by = datetime.datetime.combine(today, datetime.time(int(RULES["by"][:2]), int(RULES["by"][2:])))
    best_p, spot0 = e0, s["spot"]
    best_s, hist = spot0, []
    t = t0 + datetime.timedelta(minutes=5)
    last = (e0, s["time"])
    while t <= datetime.datetime.combine(today, datetime.time(15, 30)):
        po, pu = oc[oc.index < t], uc[uc.index < t]
        if po.empty:
            t += datetime.timedelta(minutes=5)
            continue
        prem = float(po.iloc[-1])
        spot = float(pu.iloc[-1]) if not pu.empty else spot0
        hm = f"{t:%H:%M}"
        last = (prem, hm)
        hist.append(spot)
        best_s = max(best_s, spot) if ce else min(best_s, spot)
        best_p = max(best_p, prem)
        gain, best_g = (prem / e0 - 1) * 100, (best_p / e0 - 1) * 100
        locked = best_g >= RULES["lock"] and gain <= best_g / 2
        if t >= exit_by:
            return prem, hm, "15:15 square-off"
        if s["stop"] and ((spot < s["stop"]) if ce else (spot > s["stop"])):
            return prem, hm, "stop (stock back)"
        if RULES["sl"] and gain <= -RULES["sl"]:
            return prem, hm, f"SL -{RULES['sl']:g}%"
        if gain <= -25:
            return prem, hm, "hard stop -25%"
        if RULES["tstop"] and (t - t0).seconds / 60 >= RULES["tstop"] and gain < 5 and best_g < RULES["lock"]:
            return prem, hm, "not working"
        if gain >= (RULES["tp"] or 5) and len(hist) >= 3 and not RULES["need_oi"]:
            move, back = abs(best_s - spot0), abs(best_s - spot)
            bounce = move > 0 and move / spot0 * 100 >= 0.3 and back / move * 100 >= 35
            turned = (spot < hist[-3]) if ce else (spot > hist[-3])
            if bounce and turned:
                return prem, hm, "take profit (turn)"
        if locked:
            return prem, hm, "gave back half"
        t += datetime.timedelta(minutes=5)
    return last[0], last[1], "close"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/root/stockAnalyser")
    a = ap.parse_args()
    e = env(a.root)
    kite = KiteConnect(e["KITE_API_KEY"])
    kite.set_access_token(e["KITE_ACCESS_TOKEN"])
    RULES.update(by=e.get("OI_EXIT_BY", "1515"), sl=float(e.get("OI_SL_ORDER") or 0),
                 tp=float(e.get("OI_TP_MIN") or 0), need_oi=e.get("OI_TP_NEED_OI", "0") == "1",
                 tstop=float(e.get("OI_TIME_STOP") or 0), lock=float(e.get("OI_LOCK_AT") or 20))

    sigs = today_signals(os.path.join(a.root, "oi_monitor.log"))
    if not sigs:
        print("no START signals in today's log")
        return
    today = datetime.date.today()
    nfo = pd.DataFrame(kite.instruments("NFO"))
    nfo = nfo[nfo["expiry"] >= today]
    nse = {r["tradingsymbol"]: r["instrument_token"] for r in kite.instruments("NSE")}

    def minutes(tok: int, hm: str) -> pd.DataFrame:
        t0 = datetime.datetime.combine(today, datetime.time.fromisoformat(hm))
        t1 = datetime.datetime.combine(today, datetime.time(15, 30))
        time.sleep(0.35)
        d = pd.DataFrame(kite.historical_data(tok, t0, t1, "minute"))
        if not d.empty:
            d["date"] = pd.to_datetime(d["date"]).dt.tz_localize(None)
        return d

    rows = []
    for s in sigs:
        opt = nfo[(nfo["name"] == s["name"]) & (nfo["strike"] == s["strike"]) & (nfo["instrument_type"] == s["side"])]
        if opt.empty or s["name"] not in nse:
            print(f"{s['time']} {s['name']}: contract not found")
            continue
        opt = opt.sort_values("expiry").iloc[0]
        o, u = minutes(int(opt["instrument_token"]), s["time"]), minutes(nse[s["name"]], s["time"])
        if o.empty:
            print(f"{s['time']} {s['name']}: no option data")
            continue
        hi = o.loc[o["high"].idxmax()]
        stop_t = None
        if s["stop"] and not u.empty:
            hit = u[u["close"] < s["stop"]] if s["side"] == "CE" else u[u["close"] > s["stop"]]
            stop_t = hit["date"].iloc[0] if not hit.empty else None
        before = o[o["date"] <= stop_t] if stop_t is not None else o
        best_before = before["high"].max() if not before.empty else s["alert"]
        at1515 = o[o["date"] <= datetime.datetime.combine(today, datetime.time(15, 15))]["close"]
        e0 = s["alert"]
        lot = int(opt["lot_size"])
        ex_p, ex_t, why = simulate(s, o, u, today)
        rows.append({
            "group": "TRADED" if s["what"].startswith("order") else "alert",
            "lot": lot, "exit": round(ex_p, 2), "exit_at": ex_t, "why": why,
            "pnl_1lot": round((ex_p - e0) * lot), "max_1lot": round((o["high"].max() - e0) * lot),
            "time": s["time"], "stock": s["name"], "option": opt["tradingsymbol"], "alert": e0,
            "high": round(hi["high"], 2), "high_at": f"{hi['date']:%H:%M}", "max%": round((hi["high"] / e0 - 1) * 100, 1),
            "stop_hit": f"{stop_t:%H:%M}" if stop_t is not None else "-",
            "best_before_stop%": round((best_before / e0 - 1) * 100, 1),
            "15:15": at1515.iloc[-1] if not at1515.empty else None,
            "15:15%": round((at1515.iloc[-1] / e0 - 1) * 100, 1) if not at1515.empty else None,
            "what": s["what"],
        })

    df = pd.DataFrame(rows)
    pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_colwidth", 42)
    cols = ["time", "stock", "option", "group", "lot", "alert", "exit", "exit_at", "why", "pnl_1lot",
            "high", "high_at", "max_1lot"]
    print(df[cols].to_string(index=False))
    print("\n1 lot each, entry at the alert premium, bot's exits replayed every 5 min (price signs only):")
    for name, part in (("orders the bot sent (TRADED)", df[df["group"] == "TRADED"]),
                       ("alert-only signals", df[df["group"] == "alert"]), ("all signals", df)):
        if part.empty:
            continue
        w = (part["pnl_1lot"] > 0).sum()
        print(f"  {name:30} {len(part):3} trades · {w} won / {len(part) - w} lost · "
              f"P&L ₹{part['pnl_1lot'].sum():,.0f} · best case (sold at the high) ₹{part['max_1lot'].sum():,.0f}")
    out = os.path.join(a.root, "data", "oi", str(today), "review.csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    df.to_csv(out, index=False)
    print("saved", out)


if __name__ == "__main__":
    main()
