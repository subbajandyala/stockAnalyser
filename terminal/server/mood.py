"""Market mood: how big a move NIFTY may make in the next hour (never which way). Shown in the app only, no orders.

Cron runs it every 15 minutes. It reads finished 1-minute candles of NIFTY, BANKNIFTY and VIX from Kite, works out the
same facts the model was trained on (2015-2026) and writes one small JSON file that server.py passes to the app.

  python mood.py          write the reading for now      python mood.py --at 13:30   print today's reading for that time
"""
import datetime as dt
import json
import pathlib
import sys

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).parent
TOKENS = {"NIFTY": 256265, "BANKNIFTY": 260105, "VIX": 264969}
KEEP = 520                                                        # market days of history the slow averages need


def score(model: dict, x: dict) -> float:
    """LightGBM trees, walked by hand so the bots' Python needs no new package."""
    v, total = [float(x[f]) for f in model["features"]], 0.0
    for n in model["trees"]:
        while isinstance(n, list):
            f, cut, lo, hi = n
            n = lo if v[f] <= cut else hi
        total += n
    return float(np.exp(total))


def grid(a: np.ndarray) -> tuple:
    d, m = (a[:, 0] // 86400).astype(int), ((a[:, 0] % 86400) // 60).astype(int) - 555
    k = (m >= 0) & (m < 375)
    a, d, m = a[k], d[k], m[k]
    days = np.unique(d)
    g = np.full((len(days), 375, 4), np.nan)
    g[np.searchsorted(days, d), m] = a[:, 1:5]
    return days, g


def facts(data: dict, today: int, t: int) -> dict:
    """Everything known after t minutes of the day `today` (days since 1970). Uses no candle from minute t on."""
    (dn, n), (db, b), (dv, v) = (grid(data[k]) for k in ("NIFTY", "BANKNIFTY", "VIX"))
    full = (np.isfinite(n[:, :, 3]).sum(1) >= 370) & (dn < today) | (dn == today)
    days = np.array([x for x in dn[full] if x <= today and x in set(db) and x in set(dv)])
    if not len(days) or days[-1] != today:
        raise ValueError("no candles for this day")
    n, b, v = n[np.searchsorted(dn, days)], b[np.searchsorted(db, days)], v[np.searchsorted(dv, days)]
    n[-1, t:], b[-1, t:], v[-1, t:] = np.nan, np.nan, np.nan
    if np.isfinite(n[-1, :t, 3]).sum() < t - 3 or not np.isfinite(n[-1, t - 3:t, 3]).any():
        raise ValueError("candles are missing")
    c, cb, cv = (pd.DataFrame(x[:, :, 3]).ffill(axis=1).to_numpy() for x in (n, b, v))
    hi, lo, end = np.nanmax(n[:, :, 1], 1), np.nanmin(n[:, :, 2], 1), c[:, -1]
    op = n[-1, 0, 0] if np.isfinite(n[-1, 0, 0]) else c[-1, 0]
    s, y = pd.Series(end[:-1]), -2                                 # finished days only; y = yesterday
    rng = (hi - lo) / end
    adr, pc, ph, pl, p = rng[:-1][-14:].mean(), end[y], hi[y], lo[y], c[-1, t - 1]
    x = dict(prev_ret=s.iloc[-1] / s.iloc[-2] - 1, ret5=s.iloc[-1] / s.iloc[-6] - 1, ret20=s.iloc[-1] / s.iloc[-21] - 1,
             **{f"ema{k}": s.iloc[-1] / s.ewm(span=k).mean().iloc[-1] - 1 for k in (20, 50, 200)},
             adr=adr, prev_rng=rng[y] / adr, prev_pos=(end[y] - lo[y]) / (hi[y] - lo[y]),
             t=t, dow=dt.date.fromordinal(719163 + int(today)).weekday())
    for k in (5, 15, 30):
        x[f"r{k}"] = p / (c[-1, t - k - 1] if t - k - 1 >= 0 else op) - 1
    h, lw = np.nanmax(n[-1, :t, 1]), np.nanmin(n[-1, :t, 2])
    x.update(r60=p / (c[-1, t - 61] if t >= 61 else op) - 1, open_ret=p / op - 1, gap=op / pc - 1, day_ret=p / pc - 1,
             pos=(p - lw) / max(h - lw, 1e-9), used=(h - lw) / p / adr, d_ph=p / ph - 1, d_pl=p / pl - 1)
    lr = np.diff(np.log(c[-1]), prepend=np.log(op))[:t]
    x.update(rv15=lr[-15:].std() / adr, rv30=lr[-30:].std() / adr, eff=abs(lr[-30:].sum()) / max(np.abs(lr[-30:]).sum(), 1e-12),
             rng30=(np.nanmax(n[-1, t - 30:t, 1]) - np.nanmin(n[-1, t - 30:t, 2])) / p / adr)
    for k in range(3):
        a, z = t - 5 * (k + 1), t - 5 * k
        x[f"body{k}"] = (c[-1, z - 1] / c[-1, a - 1] - 1) / adr
        x[f"c{k}hl"] = (np.nanmax(n[-1, a:z, 1]) - np.nanmin(n[-1, a:z, 2])) / p / adr
    piv = (ph + pl + pc) / 3
    x.update(bn_r15=cb[-1, t - 1] / cb[-1, t - 16] - 1, bn_rel=cb[-1, t - 1] / cb[y, -1] - p / pc, vix=cv[-1, t - 1],
             vix_ch=cv[-1, t - 1] / cv[y, -1] - 1, vix_r30=cv[-1, t - 1] / cv[-1, t - 30] - 1,
             d_piv=p / piv - 1, cpr_w=abs(2 * (piv - (ph + pl) / 2)) / p, price=p)
    return x


def reading(model: dict, data: dict, today: int, t: int) -> dict:
    x = facts(data, today, t)
    v = score(model, x)
    g = int(np.digitize(v, model["cuts"]))
    return {"day": str(dt.date.fromordinal(719163 + int(today))), "at": f"{(555 + t) // 60:02d}:{(555 + t) % 60:02d}", "grade": g,
            "pts": round(v * x["price"]), "big": int(round(0.003 * x["price"] / 5) * 5), "chance": model["chance"][g]}


def load(folder: pathlib.Path, kite, now: dt.datetime) -> dict:
    """Stored minutes plus whatever is newer at Kite. Only finished days are written back."""
    out, today = {}, int(now.replace(tzinfo=dt.timezone.utc).timestamp() // 86400)
    for n, tok in TOKENS.items():
        f = folder / f"recent_{n}.npy"
        old = np.load(f)
        last = int(old[-1, 0] // 86400)
        frm = max(dt.date.fromordinal(719163 + last), now.date() - dt.timedelta(days=58))
        got = kite.get(f"/instruments/historical/{tok}/minute", {"from": f"{frm} 09:15:00", "to": now.strftime("%Y-%m-%d %H:%M:%S")})
        new = np.array([(dt.datetime.fromisoformat(c[0][:19]).replace(tzinfo=dt.timezone.utc).timestamp(), *c[1:5])
                        for c in got["candles"]]).reshape(-1, 5)
        if len(new):
            old = np.vstack([old[old[:, 0] < new[0, 0]], new])
        done = old[old[:, 0] // 86400 < today]
        if int(done[-1, 0] // 86400) > last:
            days = np.unique(done[:, 0] // 86400)[-KEEP:]
            np.save(f.with_suffix(".tmp.npy"), done[done[:, 0] // 86400 >= days[0]])
            f.with_suffix(".tmp.npy").replace(f)
        out[n] = old
    return out


def main() -> None:
    import server as S
    now = S.now_ist()
    t = (now.hour * 60 + now.minute - 555) // 15 * 15
    if "--at" in sys.argv:
        hh, mm = sys.argv[sys.argv.index("--at") + 1].split(":")
        t = int(hh) * 60 + int(mm) - 555
    if not 30 <= t <= 330 or now.weekday() > 4:
        return
    model = json.loads((HERE / "mood_model.json").read_text())
    r = reading(model, load(S.MOOD_FILE.parent, S.Kite(), now), int(now.replace(tzinfo=dt.timezone.utc).timestamp() // 86400), t)
    print(now.strftime("%Y-%m-%d %H:%M:%S"), json.dumps(r), flush=True)
    if "--at" not in sys.argv:
        tmp = S.MOOD_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(r))
        tmp.replace(S.MOOD_FILE)


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:                                        # holiday, or Kite not answering: the app shows no reading
        print(dt.datetime.now(dt.timezone.utc).strftime("%H:%M UTC"), "no reading:", repr(ex)[:200], flush=True)
