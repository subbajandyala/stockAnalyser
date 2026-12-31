#!/usr/bin/env python3
"""Phone alerts for the chart patterns that held up in a one-year test (NIFTY, SENSEX, BANKNIFTY, 2026).

Cron runs it every 5 minutes. It reads finished candles and sends a message; it never places an order.
  python pattern_alerts.py            one check
  python pattern_alerts.py --replay   what it would have sent on the last days (sends nothing)
  python pattern_alerts.py --test     one test message
"""
import datetime as dt
import json
import sys
import time

import requests

import server as S

STATE = S.ROOT / ".pattern_alerts.json"
NAMES = ("NIFTY", "SENSEX")
STEP = {"NIFTY": 50, "SENSEX": 100}
# pattern → (candle minutes, went this way after 30 min in the one-year test, what it is)
TESTED = {
    "Squeeze": (10, 56, "highs came down and lows came up for over 2 hours, then it closed outside"),
    "Double bottom": (5, 53, "held twice at the same low, then closed above the high between them"),
    "Big rising channel": (15, 58, "moved up between two lines, then closed outside"),
    "Big ascending triangle": (10, 52, "flat top with rising lows, then closed outside"),
}


def found(rows: list, upto: int, cache: dict) -> list:
    """[(candle close time, key, title part, text, priority)] of the last two days, oldest first."""
    out = []
    for tf in sorted({v[0] for v in TESTED.values()}):
        last: dict = {}
        for m in S.marks(rows, tf, upto, {}, cache.setdefault(tf, {})):
            t = m["t"] + tf * 60
            hm = t % 86400 // 60
            for n in m["names"]:
                kind = next((k for k in TESTED if n.startswith(k)), "")
                if not kind or TESTED[kind][0] != tf or hm > 900:
                    continue
                if n == "Squeeze forming":
                    if hm <= 870:
                        up, lo = m["sq"][0][3], m["sq"][1][3]
                        out.append((t, "forming", "WAIT: squeeze forming", "WAIT, no side yet. The range is shrinking.\n"
                                    f"10-min close above {up:,.0f} = bullish, CE side.\n10-min close below {lo:,.0f} = bearish, PE side.", "default"))
                    continue
                side = "down" if "↓" in n else "up"
                if t - last.get((kind, side), 0) < 3600:
                    continue
                last[kind, side] = t
                word, opt = ("BULLISH", "CE") if side == "up" else ("BEARISH", "PE")
                txt = f"{word}: {opt} side.\n{tf}-min chart: {TESTED[kind][2]}."
                if m.get("sq") and kind != "Double bottom":
                    txt += f"\nLines: {m['sq'][0][3]:,.0f} and {m['sq'][1][3]:,.0f}. Back inside them = it failed."
                elif m["note"].startswith("bottoms"):
                    txt += f"\n{m['note'][:1].upper()}{m['note'][1:]}."
                txt += f"\nIn a 1-year test it kept going {side} {TESTED[kind][1]}% of the time after 30 min. No order placed."
                name = n if S.ARROW[side] in n else f"{n} ↑"
                out.append((t, f"{kind}|{side}", f"{word} → {opt}: {name[:1].lower() + name[1:]}", txt, "high"))
    return sorted(out, key=lambda x: x[0])


def push(title: str, body: str, prio: str) -> bool:
    e = S.read_env(S.ROOT / ".env")
    topic = e.get("PATTERN_ALERT_TOPIC") or e.get("NTFY_TOPIC")
    try:
        r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode(), timeout=10,
                          headers={"Title": title.encode(), "Priority": prio})
        if r.ok:
            return True
        print("PUSH NOT DELIVERED", r.status_code, title, flush=True)
    except Exception as ex:
        print("PUSH NOT DELIVERED", type(ex).__name__, title, flush=True)
    return False


def candles(kite, sym: str, now: dt.datetime, want: int) -> list:
    """Minute candles of the last days; waits a little for the minute `want`, which has just closed."""
    rows: list = []
    for wait in (3, 5, 0):
        try:
            data = kite.get(f"/instruments/historical/{S.INDEX[sym][0]}/minute", {
                "from": f"{now.date() - dt.timedelta(days=6)} 09:15:00", "to": now.strftime("%Y-%m-%d %H:%M:%S")})
            rows = [[int(dt.datetime.fromisoformat(c[0][:19]).replace(tzinfo=dt.timezone.utc).timestamp()), *c[1:5]]
                    for c in data["candles"]][-1500:]
            if rows and rows[-1][0] >= want:
                return rows
            err = "the last minute is not there yet"
        except Exception as ex:
            err = str(ex)[:120]
        time.sleep(wait)
    print(f"{now:%H:%M} {sym}: no fresh candles ({err})", flush=True)
    return []


def due(f: list, st: dict, sym: str, now: int) -> list:
    """What to send now: just closed, not sent before; "forming" once, then again only after a breakout or 90 min."""
    out = []
    for t, k, title, text, prio in f:
        key = f"{sym}|{k}"
        if not 0 <= now - t < 420 or st.get(key, 0) >= t or (k == "forming" and t - st.get(key, 0) < 5400):
            continue
        out.append((key, t, title, text, prio))
    return out


def main() -> None:
    now, kite = S.now_ist(), S.Kite()
    ep = int(now.replace(second=0, microsecond=0, tzinfo=dt.timezone.utc).timestamp())
    if "--test" in sys.argv:
        print("sent" if push("📐 Pattern alerts are on", "Test message. You will get squeeze and other chart pattern alerts here. No orders.", "default") else "failed")
        return
    if "--replay" in sys.argv:
        for sym in NAMES:
            rows, st, cache = candles(kite, sym, now, 0), {}, {}
            for d in sorted({r[0] // 86400 for r in rows})[-4:]:
                for hm in range(560, 931, 5):
                    up = d * 86400 + hm * 60
                    for key, t, title, text, _ in due(found([r for r in rows if r[0] < up], up, cache), st, sym, up):
                        st[key] = t
                        print(dt.datetime.fromtimestamp(up, dt.timezone.utc).strftime("%d %b %H:%M"), sym, title, "|", text.split("\n")[1])
        return
    if not S.market_open(now) or ep % 86400 // 60 < 560:
        return
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    for sym in NAMES:
        rows = candles(kite, sym, now, ep - 60)
        if not rows or rows[-1][0] // 86400 != ep // 86400:
            continue
        for key, t, title, text, prio in due(found([r for r in rows if r[0] < ep], ep, {}), st, sym, ep):
            for opt in ("CE", "PE"):
                if f"→ {opt}" in title:                      # the strike nearest the index
                    step = STEP[sym]
                    text = text.replace(f"{opt} side.", f"{opt} side, nearest strike {round(rows[-1][4] / step) * step} {opt}.", 1)
            ok = push(f"📐 {sym} {title} {rows[-1][4]:,.0f}", text, prio)
            print(f"{now:%Y-%m-%d %H:%M} {sym} {title} {'sent' if ok else 'NOT SENT'}", flush=True)
            if ok:
                st[key] = t
    STATE.write_text(json.dumps(st))


if __name__ == "__main__":
    main()
