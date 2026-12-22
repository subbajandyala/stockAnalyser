"""
The option's own 5-min chart, for the OI monitor's start trades (scripts/oi_monitor_bot.py). All off unless
set in .env:

  OI_OPT_TREND=1     entry: buy only when the option itself is rising — its last closed 5-min candle closes
                     above its Supertrend (OPT_ST_N, OPT_ST_MULT) and above its own VWAP for the day.
  OI_CONFIRM=1       entry: don't buy on the breakout scan. Wait for the next 5-min candle of the stock to close
                     beyond the broken level too, with the option's candle green → buy at the scan after it.
                     Otherwise cancelled (OI_CONFIRM_BARS candles to wait, default 1).
  OI_TRAIL_AT=20     exit: once the premium has been +20 %, the stock-based stop, the take-profit on the turn,
                     the profit lock and the opposite alert candle are off; the trade is out when a 5-min candle
                     of the option closes below its Supertrend. Hard stop −25 % and 15:15 stay.
  OI_MAX_INDEX_MOVE=1.0   entry: no new order once NIFTY has already moved ≥ 1 % (from yesterday's close) in the
                     trade's direction (PE when NIFTY is ≤ −1 %, CE when ≥ +1 %) — the move is mostly done.
"""

from __future__ import annotations

import datetime

import numpy as np
import pandas as pd

OPT_ST_N, OPT_ST_MULT = 10, 2.0


def supertrend(df: pd.DataFrame, n: int = OPT_ST_N, mult: float = OPT_ST_MULT) -> pd.DataFrame:
    """Supertrend (ATR Wilder) → df with 'st' (the line) and 'up' (True = trend up)."""
    h, l, c = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean()
    mid = (h + l) / 2
    ub, lb = (mid + mult * atr).to_numpy(), (mid - mult * atr).to_numpy()
    cv = c.to_numpy()
    fu, fl = ub.copy(), lb.copy()
    up = np.ones(len(df), dtype=bool)
    st = np.full(len(df), np.nan)
    for i in range(len(df)):
        if i:
            fu[i] = ub[i] if (ub[i] < fu[i - 1] or cv[i - 1] > fu[i - 1]) else fu[i - 1]
            fl[i] = lb[i] if (lb[i] > fl[i - 1] or cv[i - 1] < fl[i - 1]) else fl[i - 1]
            up[i] = (cv[i] > fu[i - 1]) if not up[i - 1] else not (cv[i] < fl[i - 1])
        st[i] = fl[i] if up[i] else fu[i]
    return pd.DataFrame({"st": st, "up": up}, index=df.index)


def day_vwap(df: pd.DataFrame, day: datetime.date) -> float | None:
    """The option's VWAP today from its 5-min candles (None when it carries no volume)."""
    d = df[df.index.date == day]
    v = d["volume"].astype(float) if "volume" in d else None
    if v is None or d.empty or v.sum() <= 0:
        return None
    tp = (d["high"] + d["low"] + d["close"]).astype(float) / 3
    return float((tp * v).sum() / v.sum())


class OptCharts:
    """Closed 5-min candles of option contracts (today + 3 days back for the Supertrend), one fetch per run."""

    def __init__(self, kite, today: datetime.date, now: datetime.datetime):
        self.k, self.today, self.now = kite, today, now
        self.cache: dict = {}

    def token(self, ts: str, exchange: str = "NFO") -> int:
        return int(self.k.quote([f"{exchange}:{ts}"])[f"{exchange}:{ts}"]["instrument_token"])

    def m5(self, ts: str, exchange: str = "NFO", token: int | None = None) -> pd.DataFrame | None:
        if ts not in self.cache:
            tok = token or self.token(ts, exchange)
            rows = self.k.historical_data(tok, datetime.datetime.combine(self.today - datetime.timedelta(days=4),
                                                                         datetime.time(9, 15)),
                                          self.now, "5minute")
            df = pd.DataFrame(rows)
            if df.empty:
                self.cache[ts] = None
            else:
                df["date"] = pd.to_datetime(df["date"])
                if df["date"].dt.tz is not None:
                    df["date"] = df["date"].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
                df = df.set_index("date").sort_index()
                self.cache[ts] = df[df.index + pd.Timedelta(minutes=5) <= pd.Timestamp(self.now)]
        return self.cache[ts]


def trend_ok(df: pd.DataFrame | None, day: datetime.date) -> tuple[bool, str]:
    """Entry check: the option's last closed 5-min candle above its Supertrend and its VWAP."""
    if df is None or len(df) < OPT_ST_N + 2:
        return True, "option chart n/a — not checked"
    s = supertrend(df).iloc[-1]
    c = float(df["close"].iloc[-1])
    vw = day_vwap(df, day)
    if not s["up"]:
        return False, f"option chart falling — 5-min close {c:g} below its Supertrend {s['st']:.2f}"
    if vw is not None and c < vw:
        return False, f"option below its VWAP ({c:g} < {vw:.2f})"
    return True, (f"option rising — close {c:g} > Supertrend {s['st']:.2f}"
                  + (f" · VWAP {vw:.2f}" if vw is not None else ""))


def trail_out(df: pd.DataFrame | None, since: pd.Timestamp) -> str | None:
    """Exit check once trailing: a 5-min candle of the option that started at/after `since` closed below its
    Supertrend (the trend turned) → the reason, else None."""
    if df is None or len(df) < OPT_ST_N + 2:
        return None
    s = supertrend(df)
    last = df.index[-1]
    if last < since or s["up"].iloc[-1]:
        return None
    return f"option's 5-min candle closed {float(df['close'].iloc[-1]):g} below its Supertrend {s['st'].iloc[-1]:.2f}"


def confirm_step(stock: pd.DataFrame | None, opt: pd.DataFrame | None, side: str, level: float,
                 since: pd.Timestamp, bars: int = 1) -> tuple[str | None, str]:
    """Second-candle confirmation → ("buy" | "cancel" | None (wait), reason). Looks at the stock's 5-min candles
    that started at/after `since` (the breakout scan): the first one must close beyond `level` with the option's
    candle of the same time green; up to `bars` candles are allowed for that."""
    if stock is None:
        return None, ""
    after = stock[stock.index >= since]
    if after.empty:
        return None, ""
    for t, c in after.iloc[:bars].iterrows():
        beyond = float(c["close"]) > level if side == "CE" else float(c["close"]) < level
        o = opt.loc[t] if opt is not None and t in opt.index else None
        green = o is not None and float(o["close"]) > float(o["open"])
        if beyond and (green or o is None):
            return "buy", (f"{t:%H:%M} candle closed {float(c['close']):g} "
                           f"{'above' if side == 'CE' else 'below'} {level:g}"
                           + (f", option green {float(o['open']):g} → {float(o['close']):g}" if o is not None else ""))
    if len(after) >= bars:
        c = after.iloc[bars - 1]
        return "cancel", (f"no confirmation — {after.index[bars - 1]:%H:%M} candle closed {float(c['close']):g} "
                          f"(level {level:g}) or the option's candle was red")
    return None, ""


def index_moved(kd, day: datetime.date, upto: datetime.datetime, side: str, limit: float,
                last_closed) -> str | None:
    """NIFTY already ≥ `limit` % in the trade's direction from yesterday's close → the reason, else None."""
    m10 = kd.candles("NIFTY", "10minute", day, day)
    d = kd.candles("NIFTY", "day", day - datetime.timedelta(days=10), day - datetime.timedelta(days=1))
    c = last_closed(m10, upto)
    if c is None or d.empty:
        return None
    pct = (float(c["close"]) / float(d["close"].iloc[-1]) - 1) * 100
    if (side == "PE" and pct <= -limit) or (side == "CE" and pct >= limit):
        return f"NIFTY already {pct:+.2f}% today (≥ {limit:g}% in the trade's direction) — the move is mostly done"
    return None
