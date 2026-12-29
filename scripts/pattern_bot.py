"""
Pattern Alert Bot — candle and chart patterns on the NIFTY / SENSEX index chart. NOTIFY ONLY: no orders.

Runs from cron every minute (Mon–Fri); it works in the first 2 minutes after each PAT_TF (10) minute candle
closes (09:25, 09:35 … 15:25 + the 15:30 close) and checks the candles that closed.

Candle patterns (on the candle that just closed; avg = average range of the last 20 candles):
  Doji (standard / long-legged / dragonfly / gravestone) — body ≤ 10 % of the range        (log; push if PAT_PUSH_DOJI=1)
  Hammer / Hanging man — lower wick ≥ 2 × body, small upper wick; after a fall / after a rise
  Shooting star / Inverted hammer — upper wick ≥ 2 × body, small lower wick; after a rise / after a fall
  Bullish / Bearish engulfing — body covers the previous opposite candle's body, against the trend before it
  Morning / Evening (doji) star — big candle, small (doji) candle, big opposite candle closing past the first's middle
  V-bottom / Spike top — fall ≥ 2.5 × avg to a low, then back ≥ 2 × avg within 3 candles (and the mirror)
  "After a fall / rise" = the close 6 candles back is ≥ 1 avg range above / below the previous close.

Chart patterns (swing highs / lows = the highest / lowest candle of PAT_SWING (2) candles each side; alert only
when the pattern CONFIRMS — a candle CLOSES through its line):
  Ascending / Descending / Symmetrical triangle, Rectangle — last 2 swing highs and lows
       (flat = within PAT_TOL (0.06) % of the index) → breakout ↑ / breakdown ↓
  Rising / Falling channel — highs and lows both rising / falling → break of the channel line
  Double top / bottom — 2 swing highs (lows) within PAT_TOL, close through the low (high) between them
  Head & shoulders / Inverse — 3 swings, the middle one beyond both, shoulders within 3 × PAT_TOL, close through
       the neckline (line through the 2 lows / highs between)

A pattern alone is not a trade: each push shows the trend before it and the nearest swing levels.

  python scripts/pattern_bot.py                       # live (cron every minute)
  python scripts/pattern_bot.py --replay 2026-12-29   # what it would have pushed that day (no push)
  python scripts/pattern_bot.py --replay 2026-12-29 --set PAT_TF=5
  python scripts/pattern_bot.py --dry-run --force     # scan now, print, no push
  python scripts/pattern_bot.py --test-push

.env: PAT_SYMBOLS (NIFTY,SENSEX) · PAT_TF (10) · PAT_SWING (2) · PAT_TOL (0.06) · PAT_PUSH_DOJI (0) ·
      PAT_TOPIC (default OITR_TOPIC, then oi-change-alert-index). Log: cron >> pattern_bot.log.
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from oi_trend_bot import INDEX, IST, cfg, env, kite_of, push  # noqa: E402  (small shared helpers)

ROOT = pathlib.Path(__file__).parent.parent
DATA = ROOT / "data" / "pattern"
OPEN = datetime.time(9, 15)


# ───────────────────────── candle patterns ─────────────────────────

def parts(b: dict) -> tuple[float, float, float, float]:
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    return h - l, abs(c - o), h - max(o, c), min(o, c) - l


def avg_range(bars: list, i: int, n: int = 20) -> float:
    rs = [b["high"] - b["low"] for b in bars[max(0, i - n):i]]
    return sum(rs) / len(rs) if rs else bars[i]["high"] - bars[i]["low"]


def trend_before(bars: list, i: int, ar: float, n: int = 6) -> str:
    if i - 1 - n < 0:
        return "flat"
    d = bars[i - 1]["close"] - bars[i - 1 - n]["close"]
    return "down" if d <= -ar else "up" if d >= ar else "flat"


def candle_patterns(bars: list, i: int) -> list[tuple[str, str, bool]]:
    """→ [(name, bull/bear/neutral, push?)] for the candle i."""
    b = bars[i]
    ar = avg_range(bars, i)
    rng, body, up, lo = parts(b)
    out: list = []
    if rng < 0.3 * ar or rng <= 0:
        return out
    tr = trend_before(bars, i, ar)
    green = b["close"] > b["open"]
    if body <= 0.1 * rng:
        if up <= 0.1 * rng and lo >= 0.6 * rng:
            out.append(("Dragonfly doji", "bull" if tr == "down" else "neutral", tr == "down"))
        elif lo <= 0.1 * rng and up >= 0.6 * rng:
            out.append(("Gravestone doji", "bear" if tr == "up" else "neutral", tr == "up"))
        elif up >= 0.3 * rng and lo >= 0.3 * rng and rng >= 1.2 * ar:
            out.append(("Long-legged doji", "neutral", False))
        else:
            out.append(("Doji", "neutral", False))
    elif lo >= 2 * body and up <= 0.3 * body + 0.1 * rng:
        if tr == "down":
            out.append(("Hammer", "bull", True))
        elif tr == "up":
            out.append(("Hanging man", "bear", True))
    elif up >= 2 * body and lo <= 0.3 * body + 0.1 * rng:
        if tr == "up":
            out.append(("Shooting star", "bear", True))
        elif tr == "down":
            out.append(("Inverted hammer", "bull", True))
    if i >= 1:
        p = bars[i - 1]
        _, pbody, _, _ = parts(p)
        pgreen = p["close"] > p["open"]
        if green and not pgreen and body > pbody and b["close"] >= p["open"] and b["open"] <= p["close"] \
                and tr == "down" and body >= 0.5 * ar:
            out.append(("Bullish engulfing", "bull", True))
        if not green and pgreen and body > pbody and b["close"] <= p["open"] and b["open"] >= p["close"] \
                and tr == "up" and body >= 0.5 * ar:
            out.append(("Bearish engulfing", "bear", True))
    if i >= 2:
        a, m = bars[i - 2], bars[i - 1]
        _, abody, _, _ = parts(a)
        mrng, mbody, _, _ = parts(m)
        mid = (a["open"] + a["close"]) / 2
        small = mbody <= 0.35 * abody
        doji = mrng > 0 and mbody <= 0.1 * mrng
        if abody >= 0.8 * ar and small and body >= 0.5 * ar:
            if a["close"] < a["open"] and green and b["close"] > mid:
                out.append(("Morning doji star" if doji else "Morning star", "bull", True))
            if a["close"] > a["open"] and not green and b["close"] < mid:
                out.append(("Evening doji star" if doji else "Evening star", "bear", True))
    # V-bottom / spike top: the extreme 1–3 candles ago
    lows = [(bars[j]["low"], j) for j in range(max(0, i - 3), i)]
    highs = [(bars[j]["high"], j) for j in range(max(0, i - 3), i)]
    if lows:
        lv, j = min(lows)
        before = max(x["high"] for x in bars[max(0, j - 4):j + 1])
        if before - lv >= 2.5 * ar and b["close"] - lv >= 2 * ar and b["close"] > bars[i - 1]["close"] \
                and all(x["low"] > lv for x in bars[j + 1:i]):
            out.append(("V-bottom", "bull", True))
    if highs:
        hv, j = max(highs)
        before = min(x["low"] for x in bars[max(0, j - 4):j + 1])
        if hv - before >= 2.5 * ar and hv - b["close"] >= 2 * ar and b["close"] < bars[i - 1]["close"] \
                and all(x["high"] < hv for x in bars[j + 1:i]):
            out.append(("Spike top", "bear", True))
    return out


# ───────────────────────── chart patterns ─────────────────────────

def swings(bars: list, upto: int, k: int) -> tuple[list, list]:
    """Swing highs / lows confirmed by candle `upto` (k candles each side) → [(index, price)]."""
    hs, ls = [], []
    for j in range(k, upto - k + 1):
        win = bars[j - k:j + k + 1]
        if bars[j]["high"] == max(x["high"] for x in win) and bars[j]["high"] > bars[j - 1]["high"]:
            hs.append((j, bars[j]["high"]))
        if bars[j]["low"] == min(x["low"] for x in win) and bars[j]["low"] < bars[j - 1]["low"]:
            ls.append((j, bars[j]["low"]))
    return hs, ls


def at(p1: tuple, p2: tuple, i: int) -> float:
    (t1, v1), (t2, v2) = p1, p2
    return v1 + (v2 - v1) * (i - t1) / (t2 - t1) if t2 != t1 else v2


def chart_patterns(bars: list, i: int, e: dict) -> list[tuple[str, str, str, tuple]]:
    """Patterns that CONFIRM on candle i → [(name, bull/bear, detail, key)]."""
    k = int(cfg(e, "PAT_SWING", 2))
    hs, ls = swings(bars, i, k)
    look = int(cfg(e, "PAT_LOOK", 40))
    hs = [x for x in hs if i - x[0] <= look]
    ls = [x for x in ls if i - x[0] <= look]
    c, pc = bars[i]["close"], bars[i - 1]["close"]
    tol = c * cfg(e, "PAT_TOL", 0.06) / 100
    out: list = []

    def crossed_up(level_now, level_prev):
        return c > level_now and pc <= level_prev

    def crossed_dn(level_now, level_prev):
        return c < level_now and pc >= level_prev

    # double top / bottom
    if len(hs) >= 2:
        (a, ha), (b, hb) = hs[-2], hs[-1]
        mids = [x for x in ls if a < x[0] < b]
        if abs(ha - hb) <= tol and mids and i - b <= 10:
            m = min(mids, key=lambda x: x[1])
            if min(ha, hb) - m[1] >= 3 * tol and crossed_dn(m[1], m[1]):
                out.append(("Double top", "bear", f"tops {ha:,.1f} / {hb:,.1f} · neckline {m[1]:,.1f} broken",
                            ("DT", a, b)))
    if len(ls) >= 2:
        (a, la), (b, lb) = ls[-2], ls[-1]
        mids = [x for x in hs if a < x[0] < b]
        if abs(la - lb) <= tol and mids and i - b <= 10:
            m = max(mids, key=lambda x: x[1])
            if m[1] - max(la, lb) >= 3 * tol and crossed_up(m[1], m[1]):
                out.append(("Double bottom", "bull", f"bottoms {la:,.1f} / {lb:,.1f} · neckline {m[1]:,.1f} broken",
                            ("DB", a, b)))
    # head & shoulders / inverse
    if len(hs) >= 3:
        (a, ha), (b, hb), (d, hd) = hs[-3:]
        l1 = [x for x in ls if a < x[0] < b]
        l2 = [x for x in ls if b < x[0] < d]
        if hb > max(ha, hd) + tol and abs(ha - hd) <= 3 * tol and l1 and l2 and i - d <= 10:
            n1, n2 = min(l1, key=lambda x: x[1]), min(l2, key=lambda x: x[1])
            if crossed_dn(at(n1, n2, i), at(n1, n2, i - 1)):
                out.append(("Head & shoulders", "bear", f"head {hb:,.1f} · shoulders {ha:,.1f} / {hd:,.1f} · "
                            f"neckline {at(n1, n2, i):,.1f} broken", ("HS", a, b, d)))
    if len(ls) >= 3:
        (a, la), (b, lb), (d, ld) = ls[-3:]
        h1 = [x for x in hs if a < x[0] < b]
        h2 = [x for x in hs if b < x[0] < d]
        if lb < min(la, ld) - tol and abs(la - ld) <= 3 * tol and h1 and h2 and i - d <= 10:
            n1, n2 = max(h1, key=lambda x: x[1]), max(h2, key=lambda x: x[1])
            if crossed_up(at(n1, n2, i), at(n1, n2, i - 1)):
                out.append(("Inverse head & shoulders", "bull", f"head {lb:,.1f} · shoulders {la:,.1f} / {ld:,.1f} · "
                            f"neckline {at(n1, n2, i):,.1f} broken", ("IHS", a, b, d)))
    # triangles / rectangle / channels: the last 2 swing highs and lows
    if len(hs) >= 2 and len(ls) >= 2:
        H1, H2, L1, L2 = hs[-2], hs[-1], ls[-2], ls[-1]
        if H2[0] - H1[0] >= 3 and L2[0] - L1[0] >= 3 and i > max(H2[0], L2[0]):
            dh, dl = H2[1] - H1[1], L2[1] - L1[1]
            fh, fl = abs(dh) <= tol, abs(dl) <= tol
            kind = None
            if fh and fl:
                kind = "Rectangle"
            elif fh and dl > tol:
                kind = "Ascending triangle"
            elif fl and dh < -tol:
                kind = "Descending triangle"
            elif dh < -tol and dl > tol:
                kind = "Symmetrical triangle"
            elif dh > tol and dl > tol:
                kind = "Rising channel"
            elif dh < -tol and dl < -tol:
                kind = "Falling channel"
            if kind:
                up_n = max(H1[1], H2[1]) if fh else at(H1, H2, i)
                up_p = max(H1[1], H2[1]) if fh else at(H1, H2, i - 1)
                lo_n = min(L1[1], L2[1]) if fl else at(L1, L2, i)
                lo_p = min(L1[1], L2[1]) if fl else at(L1, L2, i - 1)
                key = (kind, H1[0], H2[0], L1[0], L2[0])
                if up_n > lo_n and crossed_up(up_n, up_p):
                    out.append((f"{kind} breakout ↑", "bull",
                                f"closed {c:,.1f} above the upper line {up_n:,.1f} (lower line {lo_n:,.1f})", key + ("up",)))
                elif up_n > lo_n and crossed_dn(lo_n, lo_p):
                    out.append((f"{kind} breakdown ↓", "bear",
                                f"closed {c:,.1f} below the lower line {lo_n:,.1f} (upper line {up_n:,.1f})", key + ("dn",)))
    return out


# ───────────────────────── scan ─────────────────────────

def label(b: dict) -> str:
    return b["date"].strftime("%H:%M") if hasattr(b["date"], "strftime") else str(b["date"])[11:16]


def scan(name: str, bars: list, i: int, e: dict, st: dict, tf: int) -> tuple[str, list]:
    """Candle i just closed → (log line, pushes [(title, lines, prio)])."""
    b = bars[i]
    ar = avg_range(bars, i)
    tr = trend_before(bars, i, ar)
    seen = st.setdefault("seen", [])
    pushes, found = [], []
    k = int(cfg(e, "PAT_SWING", 2))
    hs, ls = swings(bars, i, k)
    near_hi = min((h for _, h in hs[-6:] if h > b["close"]), default=None, key=lambda h: h - b["close"])
    near_lo = max((l for _, l in ls[-6:] if l < b["close"]), default=None, key=lambda l: l - b["close"])
    ctx = (f"trend before: {tr} · swing high above {near_hi:,.1f} ({near_hi - b['close']:+.0f})" if near_hi else
           f"trend before: {tr} · no swing high above") + \
          (f" · swing low below {near_lo:,.1f} ({near_lo - b['close']:+.0f})" if near_lo else "")
    when = label(b)
    last_vs = st.setdefault("vs", {})
    for nm, side, do_push in candle_patterns(bars, i):
        if nm in ("V-bottom", "Spike top"):                 # one alert per turn, not on every candle after it
            t = str(b["date"])[:16]
            prev = last_vs.get(nm)
            last_vs[nm] = t
            if prev and (datetime.datetime.fromisoformat(t) - datetime.datetime.fromisoformat(prev)) \
                    <= datetime.timedelta(minutes=3 * tf):
                continue
        found.append(nm)
        if do_push or (e.get("PAT_PUSH_DOJI") == "1" and "oji" in nm):
            pushes.append((f"{'🟢' if side == 'bull' else '🔴' if side == 'bear' else '⚪'} {name} {tf}m: {nm} "
                           f"({when})",
                           [f"{nm} · {side if side != 'neutral' else 'indecision'} · candle {when}: O {b['open']:,.1f} "
                            f"H {b['high']:,.1f} L {b['low']:,.1f} C {b['close']:,.1f}", ctx,
                            "a candle pattern alone is not a trade — check the level and the OI. Notify only."],
                           "default"))
    cps = chart_patterns(bars, i, e)
    reversal = any(key[0] in ("DT", "DB", "HS", "IHS") for *_, key in cps)
    for nm, side, detail, key in cps:
        ks = json.dumps(key)
        if ks in seen or (reversal and key[0] not in ("DT", "DB", "HS", "IHS")):
            continue
        seen.append(ks)
        found.append(nm)
        pushes.append((f"📐 {name} {tf}m: {nm} ({when})",
                       [f"{nm} · {'bullish' if side == 'bull' else 'bearish'} · {detail}", ctx,
                        "confirmed on a candle close. Notify only."], "high"))
    line = (f"[{when}] {name} {tf}m O {b['open']:,.1f} H {b['high']:,.1f} L {b['low']:,.1f} C {b['close']:,.1f} · "
            f"trend {tr} · " + (", ".join(found) if found else "no pattern"))
    return line, pushes


def fetch(kite, name: str, day: datetime.date, tf: int, upto: datetime.datetime) -> list:
    iv = "minute" if tf == 1 else f"{tf}minute"
    return kite.historical_data(INDEX[name][2], datetime.datetime.combine(day - datetime.timedelta(days=6), OPEN),
                                upto, iv)


def names_of(e: dict) -> list[str]:
    return [x.strip().upper() for x in (e.get("PAT_SYMBOLS") or "NIFTY,SENSEX").split(",") if x.strip().upper() in INDEX]


def live(a, e: dict) -> None:
    now = datetime.datetime.now(IST).replace(tzinfo=None)
    tf = int(cfg(e, "PAT_TF", 10))
    since_open = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    if not a.force:
        if now.weekday() >= 5 or since_open < tf or now.time() > datetime.time(15, 32):
            return
        if since_open % tf > 1 and now.time() < datetime.time(15, 30):
            return                                          # only the 2 minutes after a candle closes
    topic = e.get("PAT_TOPIC") or e.get("OITR_TOPIC") or "oi-change-alert-index"
    day = DATA / str(now.date())
    day.mkdir(parents=True, exist_ok=True)
    sp = day / "state.json"
    state = json.loads(sp.read_text()) if sp.exists() else {}
    kite = kite_of(e)
    for name in names_of(e):
        try:
            bars = fetch(kite, name, now.date(), tf, now)
            closed = [b for b in bars if b["date"].replace(tzinfo=None) + datetime.timedelta(minutes=tf) <= now]
            if not closed or closed[-1]["date"].date() != now.date():
                continue                                    # no candle today yet / holiday
            st = state.setdefault(name, {})
            last = len(closed) - 1
            todo = [last] if a.force or not st.get("last") else \
                [j for j in range(max(0, last - 3), last + 1)                # missed runs: up to 3 candles back
                 if closed[j]["date"].date() == now.date() and label(closed[j]) > st["last"]]
            for i in todo:
                line, pushes = scan(name, closed, i, e, st, tf)
                st["last"] = label(closed[i])
                print(line)
                for title, lines, prio in pushes:
                    print(f"{title}\n" + "\n".join(f"   {x}" for x in lines))
                    if not a.dry_run:
                        push(topic, title, "\n".join(lines), prio)
        except Exception as ex:
            print(f"[{now:%H:%M}] {name} pattern scan failed — {ex!r}")
    if not a.dry_run:
        sp.write_text(json.dumps(state))


def replay(e: dict, day_s: str, only: str | None) -> None:
    tf = int(cfg(e, "PAT_TF", 10))
    d = datetime.date.fromisoformat(day_s)
    kite = kite_of(e)
    for name in names_of(e):
        if only and name != only.upper():
            continue
        bars = fetch(kite, name, d, tf, datetime.datetime.combine(d, datetime.time(15, 30)))
        st: dict = {}
        n = 0
        print(f"===== pattern replay {name} {tf}m {day_s} =====")
        for i, b in enumerate(bars):
            if b["date"].date() != d or i < 5:
                continue
            line, pushes = scan(name, bars, i, e, st, tf)
            print(line)
            for title, lines, _ in pushes:
                n += 1
                print(f"{title}\n" + "\n".join(f"   {x}" for x in lines))
        print(f"----- {name}: {n} pushes -----")


def main() -> None:
    ap = argparse.ArgumentParser(description="Candle / chart pattern alerts on NIFTY / SENSEX (no orders)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="scan now, any time")
    ap.add_argument("--replay", metavar="YYYY-MM-DD")
    ap.add_argument("--name")
    ap.add_argument("--test-push", action="store_true")
    ap.add_argument("--set", nargs="*", default=[], help="override settings, e.g. --set PAT_TF=5")
    a = ap.parse_args()
    e = env()
    for kv in a.set:
        k, _, v = kv.partition("=")
        e[k] = v
    if a.test_push:
        push(e.get("PAT_TOPIC") or e.get("OITR_TOPIC") or "oi-change-alert-index", "📐 Pattern bot test",
             "notifications work")
        print("sent")
    elif a.replay:
        replay(e, a.replay, a.name)
    else:
        live(a, e)


if __name__ == "__main__":
    main()
