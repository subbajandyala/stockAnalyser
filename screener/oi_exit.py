"""
Exits for the move-START trades (screener/oi_start.py) — checked every scan (5 min).

A trade is the option bought at a start. Each scan reads that stock's rows in the newest snapshot and
in the one ~10 min older, and the trade's own option (sold at its bid). In order:

  1 time          EXIT_BY (15:15) → out; nothing is carried overnight
  2 move failed   the stock is back past the level it broke (+ STOP_PCT, the stop in the entry alert)
  3 hard stop     premium HARD_STOP_PCT below the entry
  4 take profit   premium at least MIN_PROFIT_PCT up and the move is TURNING — 2 of these 3:
                    a  OI turns: near-ATM over the last ~10 min the writers on the trade's side are
                       building again (PE trade: puts added ≥ FLIP_PCT or calls covering ≥ FLIP_PCT)
                    b  bounce: the stock has given back ≥ RETRACE_PCT of its move since the entry
                    c  momentum: the stock is back against the trade vs ~10 min ago
  5 lock profit   once the premium was LOCK_AT_PCT up, out if half of that best gain is given back
Optional (all off by default, set from .env by scripts/oi_monitor_bot.py):
  SL_PCT          premium SL_PCT below the entry → out (the live bot also places this as a real SL order in
                  Kite right after the fill, so it triggers at once; this check is the backstop)
  TP_MIN          the take-profit-on-the-turn needs at least this % (instead of MIN_PROFIT_PCT)
  TP_NEED_OI      … and the OI sign (a) must be one of the two signs (the two price signs alone usually fire
                  together on any small dip)
  TIME_STOP       a trade that is not at least TIME_GAIN % up after this many minutes → out ("not working")
"""

from __future__ import annotations

import pandas as pd

EXIT_BY = "1515"
STOP_PCT = 0.30
HARD_STOP_PCT = 25.0
MIN_PROFIT_PCT = 5.0
FLIP_PCT = 1.5
RETRACE_PCT = 35.0
LOCK_AT_PCT = 20.0
SL_PCT = 0.0
TP_MIN = 0.0
TP_NEED_OI = False
TIME_STOP = 0
TIME_GAIN = 5.0
TRAIL_AT = 0.0      # OI_TRAIL_AT (e.g. 20): from this best gain the bot trails on the option's own chart
                    # (screener/oi_optchart.trail_out) — here only the hard stop / SL and 15:15 stay


def _mins(a_hm: str, b_hm: str) -> int:
    return (int(b_hm[:2]) * 60 + int(b_hm[2:4])) - (int(a_hm[:2]) * 60 + int(a_hm[2:4]))


def _near(now: pd.DataFrame, prev: pd.DataFrame, typ: str, keep: set) -> float | None:
    a = now[(now["type"] == typ) & now["strike"].isin(keep)].groupby("strike")["oi"].sum()
    b = prev[(prev["type"] == typ) & prev["strike"].isin(keep)].groupby("strike")["oi"].sum()
    j = pd.concat([a, b], axis=1, keys=["a", "b"]).dropna()
    return float((j["a"].sum() - j["b"].sum()) / j["b"].sum() * 100) if len(j) and j["b"].sum() else None


def check(tr: dict, g: pd.DataFrame, gp: pd.DataFrame | None, hm: str) -> tuple[str | None, str, float | None]:
    """→ (None | "profit" | "stop" | "time", reason, exit premium). Updates best / spot fields in tr."""
    if g is None or g.empty:
        return None, "", None
    ce = tr["side"] == "CE"
    spot = float(g["spot"].iloc[0])
    o = g[g["ts"] == tr["ts"]]
    if o.empty:
        return None, "", None
    o = o.iloc[0]
    prem = float(o["bid"] or 0) or float(o["ltp"] or 0)
    if prem <= 0:
        return None, "", None
    e = tr["entry"]
    tr["best_spot"] = max(tr.get("best_spot", spot), spot) if ce else min(tr.get("best_spot", spot), spot)
    tr["best_prem"] = max(tr.get("best_prem", e), prem)
    gain = (prem / e - 1) * 100
    tr["last_prem"], tr["last_spot"] = prem, spot
    trailing = bool(TRAIL_AT) and (tr["best_prem"] / e - 1) * 100 >= TRAIL_AT
    if trailing:
        tr["trailing"] = True
    if hm >= EXIT_BY:
        return "time", f"{EXIT_BY[:2]}:{EXIT_BY[2:]} square-off", prem
    if not trailing and ((spot < tr["stop"]) if ce else (spot > tr["stop"])):
        return "stop", f"move failed — stock {spot:g} back {'below' if ce else 'above'} {tr['stop']:g}", prem
    if SL_PCT and gain <= -SL_PCT:
        return "stop", f"stop-loss −{SL_PCT:g}% (premium {gain:+.0f}%)", prem
    if gain <= -HARD_STOP_PCT:
        return "stop", f"premium {gain:+.0f}% (hard stop −{HARD_STOP_PCT:g}%)", prem
    best_gain = (tr["best_prem"] / e - 1) * 100
    if TRAIL_AT:                       # trail mode: no take-profit on the turn / profit lock at any gain —
        return None, "", None          # below TRAIL_AT only the stops above; from it the option-chart trail
    locked = best_gain >= LOCK_AT_PCT and gain <= best_gain / 2
    if TIME_STOP and tr.get("opened") and _mins(tr["opened"], hm) >= TIME_STOP and gain < TIME_GAIN \
            and best_gain < LOCK_AT_PCT:
        return "stop", f"not working — {gain:+.0f}% after {_mins(tr['opened'], hm)} min (needs +{TIME_GAIN:g}%)", prem
    if gain < (TP_MIN or MIN_PROFIT_PCT) or gp is None or gp.empty:
        if locked:
            return "profit", f"gave back half of the best +{best_gain:.0f}% (now {gain:+.0f}%)", prem
        return None, "", None
    strikes = sorted(g["strike"].unique())
    i = min(range(len(strikes)), key=lambda j: abs(strikes[j] - spot))
    c = _near(g, gp, "CE", set(strikes[max(0, i - 1): i + 4]))
    p = _near(g, gp, "PE", set(strikes[max(0, i - 3): i + 2]))
    signs = []
    if c is not None and p is not None:
        if ce and (c >= FLIP_PCT or p <= -FLIP_PCT):
            signs.append(f"OI turning: calls {c:+.1f}% · puts {p:+.1f}% in 10 min")
        if not ce and (p >= FLIP_PCT or c <= -FLIP_PCT):
            signs.append(f"OI turning: puts {p:+.1f}% · calls {c:+.1f}% in 10 min")
    move = abs(tr["best_spot"] - tr["entry_spot"])
    back = abs(tr["best_spot"] - spot)
    if move > 0 and move / tr["entry_spot"] * 100 >= 0.3 and back / move * 100 >= RETRACE_PCT:
        signs.append(f"bounced {back / move * 100:.0f}% of the move")
    sp = float(gp["spot"].iloc[0])
    if (spot < sp) if ce else (spot > sp):
        signs.append(f"stock turned ({sp:g} → {spot:g} in 10 min)")
    if len(signs) >= 2 and (not TP_NEED_OI or signs[0].startswith("OI turning")):
        return "profit", f"take profit {gain:+.0f}% — the move is turning: " + " · ".join(signs), prem
    if locked:
        return "profit", f"gave back half of the best +{best_gain:.0f}% (now {gain:+.0f}%)", prem
    return None, "", None
