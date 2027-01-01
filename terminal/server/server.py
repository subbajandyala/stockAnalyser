"""
MarketPulse Terminal — the droplet side of the Windows app.

Reads what the bots already produce (Redis ticks, oi_trend.log, data/oitrend/<day>/*.csv) and Kite's positions,
orders and funds, and streams it to the app over one WebSocket. It never places, changes or cancels an order.
The only things it can change are the bots' own buy switches in .env (STOP ALL / resume the OI bot).

Access: binds to MPT_HOST only (the droplet's Tailscale address) and every connection must send the key kept in
MPT_KEY_FILE. Kite is polled only while an app is connected.

  MPT_HOST=100.x.y.z python server.py        MPT_PORT (8765) · MPT_ROOT (/root/stockAnalyser) · MPT_PULSE · MPT_IOS
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import csv
import datetime as dt
import hmac
import json
import os
import pathlib
import re
import secrets
import tempfile
import time

import redis.asyncio as aioredis
import requests
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

VERSION = "1.5.0"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ROOT = pathlib.Path(os.environ.get("MPT_ROOT", "/root/stockAnalyser"))
PULSE = pathlib.Path(os.environ.get("MPT_PULSE", "/root/pulse"))
IOS = pathlib.Path(os.environ.get("MPT_IOS", "/root/ios"))
ALERT_FILE = pathlib.Path(os.environ.get("MPT_ALERTS", "/root/.marketpulse_terminal_alerts.jsonl"))
MOOD_FILE = pathlib.Path(os.environ.get("MPT_MOOD", "/root/prediction_model/mood.json"))
NTFY = os.environ.get("MPT_NTFY", "wss://ntfy.sh")
KEY_FILE = pathlib.Path(os.environ.get("MPT_KEY_FILE", "/root/.marketpulse_terminal_key"))
INDEX = {"NIFTY": (256265, "NSE:NIFTY 50"), "SENSEX": (265, "BSE:SENSEX"), "BANKNIFTY": (260105, "NSE:NIFTY BANK")}
VIX = "NSE:INDIA VIX"
MONTHS = {**{str(i): i for i in range(1, 10)}, "O": 10, "N": 11, "D": 12}


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST).replace(tzinfo=None)


def market_open(t: dt.datetime | None = None) -> bool:
    t = t or now_ist()
    return t.weekday() < 5 and dt.time(9, 15) <= t.time() <= dt.time(15, 30)


# ───────────────────────── .env ─────────────────────────

def read_env(p: pathlib.Path) -> dict:
    out: dict = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def write_env(p: pathlib.Path, changes: dict) -> None:
    """Set KEY=VALUE lines (None removes the line), keep everything else, replace the file in one step."""
    p = p.resolve()
    lines, left = p.read_text(encoding="utf-8").splitlines(), dict(changes)
    out = []
    for line in lines:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in changes:
            if left.get(k) is not None:
                out.append(f"{k}={left[k]}")
            left[k] = None                                   # a repeated line goes too
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in left.items() if v is not None]
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".env.mpt")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    os.chmod(tmp, p.stat().st_mode & 0o777)
    os.replace(tmp, p)


# ───────────────────────── oi_trend.log ─────────────────────────

RE_SCAN = re.compile(r"^\[(\d\d:\d\d)\] (NIFTY|SENSEX|BANKNIFTY) ([\d.]+) · (\w+) \(diff ([+-]?\d+)%\)")
RE_BUY = re.compile(r"^(\S+) BUY (CE|PE) — (\w+) (\S+) (?:CE|PE) \(([\d-]+)\) @ ₹([\d.]+)\s+\[([^\]]+)\]")
RE_EXIT = re.compile(r"^(?:\[(\d\d:\d\d):\d\d\] fast: )?(❌ STOP|🚪 EXIT|🔒 LOCK|⏰ EXIT|💰 LOT 1|💰 TARGET|✂️ HALF|🛟 KITE SL|✋ MANUAL) "
                     r"(CE|PE) — (\w+) (.+?)(?: · exit|: position)")
RE_SKIP = re.compile(r"^\s+(NIFTY|SENSEX|BANKNIFTY) (\w+) (CE|PE) skipped: (.+)")
RE_NOTR = re.compile(r"^\s+(NIFTY|SENSEX|BANKNIFTY) (.+?): no trade, (.+)")
RE_LEVEL = re.compile(r"([^·|]+?) ([\d,]+) \([+-]?\d+\)")


class OiLog:
    """Follows today's part of oi_trend.log → feed items, levels and walls per index."""

    def __init__(self, path: pathlib.Path):
        self.path, self.want = path, ""
        self.reset()

    def reset(self) -> None:
        self.pos, self.day, self.hm, self.sym = 0, "", "", ""
        self.feed: list = []
        self.levels: dict = {}
        self.walls: dict = {}
        self.bias: dict = {}
        self.wait: list = []
        self.cur: dict | None = None
        self.tail = b""
        self.last_scan = ""

    def poll(self, today: str) -> list:
        """Read what was added since the last call → the new feed items."""
        if not self.path.exists():
            return []
        if self.path.stat().st_size < self.pos or today != self.want:       # new file / new day: read again
            self.reset()
            self.want = today
        with self.path.open("rb") as fh:
            fh.seek(self.pos)
            data = self.tail + fh.read()
            self.pos = fh.tell()
        cut = data.rfind(b"\n") + 1
        self.tail, n0 = data[cut:], len(self.feed)
        for line in data[:cut].decode("utf-8", "replace").splitlines():
            if line.startswith("===== OI trend "):
                self.day = line.split()[3]
                if self.day == today:
                    self.feed, self.levels, self.walls, self.bias, self.wait, self.cur, n0 = [], {}, {}, {}, [], None, 0
            elif self.day == today:
                self.line(line)
        return self.feed[n0:]

    def add(self, item: dict) -> dict:
        self.feed.append(item)
        return item

    def line(self, s: str) -> None:
        m = RE_SCAN.match(s)
        if m:
            self.hm, self.sym, self.last_scan = m[1], m[2], m[1]
            self.bias[m[2]] = {"bias": m[4], "diff": int(m[5])}
            for w in self.wait:                              # skip lines are printed just before their scan line
                self.add(dict(w, time=m[1]))
            self.wait, self.cur = [], None
            return
        m = RE_SKIP.match(s)
        if m:
            self.wait.append({"kind": "skip", "sym": m[1], "side": m[3], "title": f"{m[1]} {m[3]} skipped",
                              "text": m[4]})
            return
        m = RE_NOTR.match(s)
        if m:
            self.wait.append({"kind": "skip", "sym": m[1], "side": "", "title": f"{m[1]} {m[2]}", "text": m[3]})
            return
        m = RE_BUY.match(s)
        if m:
            self.cur = self.add({"kind": "signal", "sym": m[3], "side": m[2], "time": self.hm, "strike": m[4],
                                 "expiry": m[5], "prem": float(m[6]), "tag": m[7], "status": "",
                                 "title": f"{m[3]} {m[4]} {m[2]}", "text": ""})
            return
        m = RE_EXIT.match(s)
        if m:
            self.cur = self.add({"kind": "exit", "sym": m[4], "side": m[3], "time": m[1] or self.hm,
                                 "title": f"{m[2].split(' ', 1)[1]} · {m[4]} {m[5]}", "text": ""})
            return
        t = s.strip()
        if self.cur is not None:
            if t.startswith("why: "):
                self.cur["text"] += (" · " if self.cur["text"] else "") + t[5:]
            elif t.startswith("stop: "):
                self.cur["stop"] = t[6:]
            elif t.startswith("entry ") and self.cur["kind"] == "exit":
                self.cur["text"] = t
            elif t.startswith(("order ✓", "order ✗", "no order", "sell ✗")):
                self.cur["status"] = t
        if t.startswith("levels: "):
            self.levels[self.sym] = [[float(v.replace(",", "")), nm.strip()] for nm, v in
                                     RE_LEVEL.findall(t[8:].replace("below ", "").replace("above ", ""))]
        elif " · walls CE " in t:
            w = re.search(r"walls CE (\d+) .*?/ PE (\d+)", t)
            if w:
                self.walls[self.sym] = [int(w[1]), int(w[2])]


# ───────────────────────── OI rows ─────────────────────────

def oi_rows(day: str, sym: str) -> list:
    p = ROOT / "data" / "oitrend" / day / f"{sym}.csv"
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            with contextlib.suppress(TypeError, ValueError, KeyError):
                out.append([r["time"][:5]] + [float(r[k] or 0) for k in
                                              ("spot", "ce_chg", "pe_chg", "ce_prem", "pe_prem", "fut", "ce_oi", "pe_oi", "atm")]
                           + [r.get("expiry") or ""])
    return out


def last_day() -> str:
    """Today when it has data, else the last day that has."""
    base = ROOT / "data" / "oitrend"
    days = sorted(d.name for d in base.glob("20??-??-??") if (d / "NIFTY.csv").exists()) if base.exists() else []
    return days[-1] if days else str(now_ist().date())


# ───────────────────────── Kite (read only) ─────────────────────────

class Kite:
    def __init__(self):
        self.s = requests.Session()

    def get(self, path: str, params=None):
        e = read_env(ROOT / ".env")
        r = self.s.get("https://api.kite.trade" + path, params=params, timeout=8, headers={
            "X-Kite-Version": "3", "Authorization": f"token {e.get('KITE_API_KEY', '')}:{e.get('KITE_ACCESS_TOKEN', '')}"})
        if r.status_code != 200:
            with contextlib.suppress(ValueError):
                raise RuntimeError(r.json().get("message") or f"Kite {r.status_code}")
            raise RuntimeError(f"Kite {r.status_code}")
        return r.json()["data"]


_expiry_cache: dict = {}


def expiry_of(ts: str, today: dt.date) -> dt.date | None:
    """Expiry of an option symbol: the bots' instrument list first, else the weekly form (NIFTY2710525200PE)."""
    if _expiry_cache.get("day") != today:
        _expiry_cache.clear()
        _expiry_cache["day"] = today
        files = sorted((ROOT / "data" / "oitrend").glob("instr_*.json"))
        if files:
            with contextlib.suppress(Exception):
                for name, exps in json.loads(files[-1].read_text()).items():
                    if isinstance(exps, dict) and name != "_fut":           # "_v" is a number
                        for x, legs in exps.items():
                            for leg in legs:
                                _expiry_cache[leg["ts"]] = dt.date.fromisoformat(x)
    if ts in _expiry_cache:
        return _expiry_cache[ts]
    m = re.match(r"^[A-Z&-]+?(\d\d)([1-9OND])(\d\d)\d+(?:\.\d+)?(?:CE|PE)$", ts)
    if m:
        with contextlib.suppress(ValueError):
            return dt.date(2000 + int(m[1]), MONTHS[m[2]], int(m[3]))
    return None


def underlying(ts: str) -> str:
    return next((n for n in ("BANKNIFTY", "NIFTY", "SENSEX") if re.match(rf"^{n}\d", ts)), "")


def build_positions(net: list, orders: list, gtts: list, funds: float | None, peaks: dict, levels: dict, spots: dict,
                    now: dt.datetime) -> dict:
    """Kite's raw lists → what the Positions page shows, with the warnings for each open position."""
    today, rows, warns = now.date(), [], []
    stops: dict = {}
    for o in orders:
        if o.get("status") in ("TRIGGER PENDING", "OPEN") and o.get("transaction_type") == "SELL" \
                and o.get("order_type") in ("SL", "SL-M"):
            stops.setdefault(o["tradingsymbol"], []).append((float(o.get("trigger_price") or 0),
                                                             int(o.get("pending_quantity") or o.get("quantity") or 0)))
    for g in gtts:
        if g.get("status") == "active" and any(x.get("transaction_type") == "SELL" for x in g.get("orders", [])):
            c = g.get("condition", {})
            tv = [float(x) for x in c.get("trigger_values", [])]
            below = [x for x in tv if x < float(c.get("last_price") or 0)] or (tv if len(tv) == 1 else [])
            if below:
                stops.setdefault(c.get("tradingsymbol"), []).append((min(below), int(g["orders"][0].get("quantity") or 0)))
    for p in net:
        q, ts = int(p.get("quantity") or 0), p["tradingsymbol"]
        ltp, avg = float(p.get("last_price") or 0), float(p.get("average_price") or 0)
        row = {"ts": ts, "ex": p.get("exchange"), "product": p.get("product"), "qty": q, "avg": round(avg, 2), "ltp": ltp,
               "pnl": round(float(p.get("pnl") or 0), 2), "value": round(q * ltp, 2), "stop": None, "warn": []}
        rows.append(row)
        if not q:
            continue
        opt = ts.endswith(("CE", "PE")) and p.get("exchange") in ("NFO", "BFO")
        key = f"{ts}|{p.get('product')}"
        peak = peaks[key] = max(peaks.get(key, 0.0), ltp, avg if q > 0 else 0.0)
        row["peak"] = round(peak, 2)
        w = row["warn"]
        if q > 0 and opt:
            st = stops.get(ts, [])
            if st:
                row["stop"] = max(x[0] for x in st)
                if sum(x[1] for x in st) < q:
                    w.append(["part_stop", 2, f"stop covers only {sum(x[1] for x in st)} of {q}"])
            else:
                w.append(["no_stop", 3, "no stop loss"])
            if ltp and avg and ltp <= avg * 0.9:
                w.append(["loss", 2, f"down {(1 - ltp / avg) * 100:.0f}% from your buy price"])
            elif ltp and peak > avg * 1.05 and ltp <= peak * 0.85:
                w.append(["giveback", 2, f"down {(1 - ltp / peak) * 100:.0f}% from its high of ₹{peak:g}"])
            u = underlying(ts)
            lv = levels.get(u) or {}
            if u in spots and spots[u]:
                if ts.endswith("CE") and lv.get("below") and spots[u] < lv["below"][0] * 0.9998:
                    w.append(["level", 3, f"{u} broke below {lv['below'][1]} {lv['below'][0]:,.0f}"])
                if ts.endswith("PE") and lv.get("above") and spots[u] > lv["above"][0] * 1.0002:
                    w.append(["level", 3, f"{u} broke above {lv['above'][1]} {lv['above'][0]:,.0f}"])
        if q < 0 and opt:
            w.append(["short", 3, "short option: the loss has no limit"])
        if opt:
            x = expiry_of(ts, today)
            if x:
                n = (x - today).days
                row["expiry"], row["days"] = str(x), n
                if n <= 1:
                    w.append(["expiry", 3 if n <= 0 else 2, "expires today" if n <= 0 else "expires tomorrow"])
        if p.get("product") == "MIS" and dt.time(15, 5) <= now.time() <= dt.time(15, 30):
            w.append(["mis", 3, "intraday position still open, Zerodha squares it off soon"])
    rows.sort(key=lambda r: (r["qty"] == 0, -abs(r["value"])))
    rej = [o for o in orders if o.get("status") == "REJECTED"]
    by: dict = {}
    for o in rej:
        k = (o["tradingsymbol"], o["transaction_type"], (o.get("status_message") or "")[:140])
        g = by.setdefault(k, {"ts": k[0], "side": k[1], "why": k[2], "n": 0, "last": ""})
        g["n"] += 1
        g["last"] = max(g["last"], str(o.get("order_timestamp") or "")[11:16])
    for g in by.values():
        if g["n"] >= 3:
            warns.append([f"rej|{g['ts']}|{g['side']}", 3, f"{g['ts']} {g['side']} rejected {g['n']} times — a bot may be repeating it"])
    done = [{"time": str(o.get("order_timestamp") or "")[11:16], "ts": o["tradingsymbol"], "side": o["transaction_type"],
             "qty": int(o.get("filled_quantity") or o.get("quantity") or 0), "price": float(o.get("average_price") or o.get("price") or 0),
             "status": o.get("status"), "tag": o.get("tag") or ""} for o in orders if o.get("status") != "REJECTED"]
    done.sort(key=lambda o: o["time"], reverse=True)
    return {"rows": rows, "warns": warns, "orders": done[:60], "rejected": sorted(by.values(), key=lambda g: g["last"], reverse=True),
            "n_rejected": len(rej), "funds": funds, "pnl": round(sum(r["pnl"] for r in rows), 2),
            "at": now.strftime("%H:%M:%S")}


# ───────────────────────── bots ─────────────────────────

OFF = {"agent", "cpr", "hammer"}   # switched off by the user on 31 Dec 2026; remove an id here when its bot is started again


def next_expiry(today: dt.date) -> tuple:
    """(date, names) of the nearest NIFTY / SENSEX option expiry, from the OI bot's newest instrument list."""
    files = sorted((ROOT / "data" / "oitrend").glob("instr_*.json"))
    with contextlib.suppress(Exception):
        d = json.loads(files[-1].read_text())
        by = {n: min(x for x in d[n] if x >= str(today)) for n in ("NIFTY", "SENSEX") if isinstance(d.get(n), dict)}
        first = min(by.values())
        return dt.date.fromisoformat(first), " and ".join(n for n, x in by.items() if x == first)
    return None, ""


def bot_list(now: dt.datetime) -> list:
    e = read_env(ROOT / ".env")
    pe = {**read_env(PULSE / ".env"), **read_env(PULSE / ".env.local")}
    on = lambda k: e.get(k, "0") == "1"                                                             # noqa: E731
    stopped = e.get("OITR_MAX_ORDERS") == "0"
    oi_state = "off" if not on("OITR_AUTO_TRADE") else "stopped" if stopped else "on"
    entry = "candle + 3-min OI" if e.get("OITR_ENTRY") == "candle" else "15-min OI"
    L = [("oi", "OI bot", f"NIFTY and SENSEX, {entry} entry", ROOT / "oi_trend.log", 3, oi_state),
         ("pulse", "NIFTY Pulse", "NIFTY 5-min pullbacks", PULSE / "pulse_bot.log", 8,
          "on" if pe.get("PULSE_MODE") == "live" and pe.get("PULSE_CONFIRM_LIVE") == "1" else "off"),
         ("ios", "Index bot", "Market structure and OI", IOS / "index_bot.log", 8, "on" if on("IOS_AUTO_TRADE") else "off"),
         ("chart", "Chart bot", "3-min candles", ROOT / "chart_bot.log", 3,
          "on" if on("KITE_AUTO_TRADE") and e.get("CHART_AUTO_TRADE", "1") == "1" else "off"),
         ("oimon", "OI monitor", "All F&O stocks", ROOT / "oi_monitor.log", 12, "on" if on("OI_AUTO_TRADE") else "off"),
         ("gamma", "Gamma bot", "Expiry day only", ROOT / "gamma_trap.log", 0, "none"),
         ("agent", "Agent flow", "OI and momentum alerts", ROOT / "agent_flow.log", 12, "none"),
         ("cpr", "CPR + ADX", "25 stocks, until 14:30", ROOT / "cpr_adx.log", 0, "none"),
         ("hammer", "Hammer scan", "Nifty 500 stocks", ROOT / "hammer_aroon.log", 15, "none")]
    out = []
    for bid, name, what, log, limit, orders in L:
        age = (time.time() - log.stat().st_mtime) / 60 if log.exists() else None
        if age is None:
            state = "missing"
        elif not market_open(now) or now.time() < dt.time(9, 15 + 15):
            state = "ok" if limit and age <= limit else "idle"
        else:
            state = "ok" if limit == 0 or age <= limit else "late"
        if bid == "gamma":
            day, names = next_expiry(now.date())
            if day and day != now.date():
                state, what = "idle", f"Expiry days only. Next: {names}, {day:%a} {day.day} {day:%b}"
        if bid in OFF:
            state, what = "idle", "Switched off"
        out.append({"id": bid, "name": name, "what": what, "state": state, "orders": orders,
                    "age": None if age is None else round(age, 1)})
    return out


def stop_all() -> list:
    """No bot buys anything new. The OI bot keeps managing and selling what it holds (OITR_MAX_ORDERS=0)."""
    did, e, ch = [], read_env(ROOT / ".env"), {}
    if e.get("OITR_AUTO_TRADE") == "1" and e.get("OITR_MAX_ORDERS") != "0":
        ch["OITR_MAX_ORDERS"] = "0"
        did.append("OI bot: no new buys, exits still work")
    for k, n in (("KITE_AUTO_TRADE", "Chart bot"), ("CHART_AUTO_TRADE", "Chart bot"), ("OI_AUTO_TRADE", "OI monitor"),
                 ("IOS_AUTO_TRADE", "Index bot"), ("KITE2_AUTO_TRADE", "Second account")):
        if e.get(k) == "1":
            ch[k] = "0"
            # chart_bot reads .env only when it starts
            did.append(f"{n}: orders off" + (" from its next start" if n in ("Chart bot", "Second account") else ""))
    if ch:
        write_env(ROOT / ".env", ch)
    pl = PULSE / ".env.local"
    if read_env(pl).get("PULSE_MODE") == "live":
        write_env(pl, {"PULSE_MODE": "paper", "PULSE_CONFIRM_LIVE": "0"})
        did.append("NIFTY Pulse: orders off from its next start")
    return did or ["Nothing was on"]


def resume_oi() -> list:
    e = read_env(ROOT / ".env")
    if e.get("OITR_MAX_ORDERS") == "0":
        write_env(ROOT / ".env", {"OITR_MAX_ORDERS": None})
        return ["OI bot: new buys are on again"]
    return ["OI bot was not stopped"]


# ───────────────────────── OI + chart: what the bot is waiting for ─────────────────────────
_rules: dict = {"sig": None}


def bot_rules() -> dict:
    """The candle and OI rules, taken from the installed bot's own file, so this page can never disagree with it.
    Only these small functions are loaded; the bot itself is not started."""
    p = ROOT / "scripts" / "oi_trend_bot.py"
    sig = p.stat().st_mtime
    if _rules["sig"] != sig:
        want = {"mins", "same_set", "candle_name", "candle3", "oi_side"}
        body = [n for n in ast.parse(p.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef) and n.name in want]
        if {n.name for n in body} != want:
            raise RuntimeError("the bot's candle rules were not found")
        ns: dict = {"datetime": dt}
        exec(compile(ast.fix_missing_locations(ast.Module([ast.ImportFrom("__future__", [ast.alias("annotations")], 0), *body], [])), str(p), "exec"), ns)
        _rules.update(ns, sig=sig)
    return _rules


PATTERNS = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "pattern_bot.py"
_pat: dict = {}


def pattern_rules() -> dict:
    """The candle and chart pattern rules of the user's own pattern_bot.py. The bot itself is not started."""
    if not _pat:
        want = {"parts", "avg_range", "trend_before", "candle_patterns", "swings", "at", "chart_patterns"}
        body = [n for n in ast.parse(PATTERNS.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef) and n.name in want]
        ns: dict = {"cfg": lambda e, k, d: float(e.get(k) or d)}
        exec(compile(ast.fix_missing_locations(ast.Module([ast.ImportFrom("__future__", [ast.alias("annotations")], 0), *body], [])),
                     str(PATTERNS), "exec"), ns)
        _pat.update(ns)
    return _pat


def pattern_lines(b: list, i: int, key: tuple) -> list:
    """The lines of a chart pattern: [[t1, v1, t2, v2], …]."""
    P, hi, lo = pattern_rules(), (lambda j: (j, b[j]["high"])), (lambda j: (j, b[j]["low"]))
    seg = lambda p, q: [b[p[0]]["t"], round(p[1], 2), b[q[0]]["t"], round(q[1], 2)]                 # noqa: E731
    if key[0] in ("DT", "DB"):
        top, neck = (hi, min) if key[0] == "DT" else (lo, max)
        f = lo if key[0] == "DT" else hi
        m = neck((f(j) for j in range(key[1] + 1, key[2])), key=lambda x: x[1])
        return [seg(top(key[1]), top(key[2])), seg(m, (i, m[1]))]
    if key[0] in ("HS", "IHS"):
        top, neck, f = (hi, min, lo) if key[0] == "HS" else (lo, max, hi)
        _, a, h, d = key
        n1, n2 = (neck((f(j) for j in range(x + 1, y)), key=lambda q: q[1]) for x, y in ((a, h), (h, d)))
        return [seg(top(a), top(h)), seg(top(h), top(d)), seg(n1, (i, P["at"](n1, n2, i)))]
    _, h1, h2, l1, l2, _ = key
    return [seg(hi(h1), (i, P["at"](hi(h1), hi(h2), i))), seg(lo(l1), (i, P["at"](lo(l1), lo(l2), i)))]


def squeeze(b: list, i: int, tf: int, mins: int = 150) -> dict | None:
    """A triangle squeeze on today's candles before i: a high and a low early on, then lower highs and higher lows.
    → {"state": "forming" / "up" / "down", "up": (j1, v1, v at i), "lo": (…)} — only candles up to i are used."""
    day, d0 = b[i]["t"] // 86400, i
    while d0 > 0 and b[d0 - 1]["t"] // 86400 == day:
        d0 -= 1
    need = max(8, -(-mins // tf))
    for s in range(d0, i - need + 1):                       # the longest one first
        w = range(s, i)
        h1, l1 = max(w, key=lambda j: b[j]["high"]), min(w, key=lambda j: b[j]["low"])
        n, size = i - s, b[h1]["high"] - b[l1]["low"]
        if min(h1, l1) != s or max(h1, l1) - s > 0.45 * n or size < 0.0015 * b[i]["close"]:
            continue
        gap = max(3, n // 5)
        far_h, far_l = range(h1 + gap, i), range(l1 + gap, i)
        if not far_h or not far_l:
            continue
        mh = max((b[j]["high"] - b[h1]["high"]) / (j - h1) for j in far_h)
        ml = min((b[j]["low"] - b[l1]["low"]) / (j - l1) for j in far_l)
        up, lo = (lambda j: b[h1]["high"] + mh * (j - h1)), (lambda j: b[l1]["low"] + ml * (j - l1))   # noqa: E731
        if mh >= 0 or ml <= 0 or up(i) - up(s) > -0.1 * size or lo(i) - lo(s) < 0.1 * size:
            continue                                        # both lines must lean inwards
        if not 0.1 * size <= up(i) - lo(i) <= 0.6 * size:
            continue
        tol = 0.05 * size
        if any(b[j]["close"] > up(j) + tol for j in range(h1, i)) or any(b[j]["close"] < lo(j) - tol for j in range(l1, i)):
            continue                                        # it has already broken out
        c = b[i]["close"]
        return {"state": "up" if c > up(i) + tol else "down" if c < lo(i) - tol else "forming",
                "up": (h1, b[h1]["high"], up(i)), "lo": (l1, b[l1]["low"], lo(i)), "start": s}
    return None


KIND = {(-1, 1): "symmetrical triangle", (0, 1): "ascending triangle", (-1, 0): "descending triangle", (0, 0): "range",
        (1, 1): "rising", (-1, -1): "falling"}
BIG = ("ascending triangle", "rising channel")               # the ones that held up in the one-year test


def big_shape(b: list, s: int, i: int) -> dict | None:
    """The outer lines of candles s … i−1 and the shape they form (3 touches each)."""
    n, hs, ls = i - s, [x["high"] for x in b[s:i]], [x["low"] for x in b[s:i]]
    size = max(hs) - min(ls)

    def edge(v, g):                                          # the longest side of the outer edge
        pts: list = []
        for j, x in enumerate(v):
            while len(pts) > 1 and (pts[-1][1] - pts[-2][1]) * (j - pts[-1][0]) * g <= (x - pts[-1][1]) * (pts[-1][0] - pts[-2][0]) * g:
                pts.pop()
            pts.append((j, x))
        return max(zip(pts, pts[1:]), key=lambda z: z[1][0] - z[0][0])

    if size <= 0:
        return None
    (a, a2), (c, c2) = edge(hs, 1), edge(ls, -1)
    mu, ml = (a2[1] - a[1]) / (a2[0] - a[0]), (c2[1] - c[1]) / (c2[0] - c[0])
    up, lo = (lambda j: a[1] + mu * (j - s - a[0])), (lambda j: c[1] + ml * (j - s - c[0]))         # noqa: E731
    lean = lambda m: 0 if abs(m * n) < 0.15 * size else 1 if m > 0 else -1                          # noqa: E731
    kind, w0, w1 = KIND.get((lean(mu), lean(ml))), up(s) - lo(s), up(i) - lo(i)
    if not kind or min(a2[0] - a[0], c2[0] - c[0]) < 0.35 * n or w1 <= 0.08 * size:
        return None
    if sum(abs(up(s + j) - v) <= 0.08 * size for j, v in enumerate(hs)) < 3 or \
            sum(abs(lo(s + j) - v) <= 0.08 * size for j, v in enumerate(ls)) < 3:
        return None
    if "triangle" in kind and w1 > 0.75 * w0:
        return None
    if kind in ("rising", "falling"):
        if w1 >= 1.3 * w0:
            return None
        kind += " wedge" if w1 < 0.7 * w0 else " channel"
    return {"kind": kind, "up": up, "lo": lo, "size": size, "h": s + a[0], "l": s + c[0]}


def big_break(b: list, i: int, tf: int) -> dict | None:
    """Candle i closes outside a big ascending triangle or rising channel of today (1 to 4 hours long)."""
    d0, day, c, pc = i, b[i]["t"] // 86400, b[i]["close"], b[i - 1]["close"]
    while d0 > 0 and b[d0 - 1]["t"] // 86400 == day:
        d0 -= 1
    for mins in (240, 180, 150, 120, 90, 60):
        n = -(-mins // tf)
        if n < 8 or i - n < d0:
            continue
        x = big_shape(b, i - n, i)
        if not x or x["size"] < 0.0015 * c:
            continue
        up, lo, tol = x["up"], x["lo"], 0.05 * x["size"]
        st = "up" if c > up(i) + tol and pc <= up(i - 1) + tol else "down" if c < lo(i) - tol and pc >= lo(i - 1) - tol else ""
        if st:                                               # the longest shape that breaks decides
            return None if x["kind"] not in BIG and "wedge" not in x["kind"] else {"name": x["kind"], "state": st, "up": (x["h"], up(x["h"]), up(i)), "lo": (x["l"], lo(x["l"]), lo(i))}
    return None


ARROW = {"up": "breakout ↑", "down": "breakdown ↓"}


def two_lines(b: list, i: int, x: dict) -> list:
    return [[b[j]["t"], round(v, 2), b[i]["t"], round(e, 2)] for j, v, e in (x["up"], x["lo"]) if j < i]


def weak_marks(b: list, i: int, tf: int) -> list:
    """Known patterns that were no better than a coin flip in the one-year test: only drawn, never alerted.
    → [(name, "up" / "down", lines)]"""
    day, d0 = b[i]["t"] // 86400, i
    while d0 > 0 and b[d0 - 1]["t"] // 86400 == day:
        d0 -= 1
    if i - d0 < 2:
        return []
    c, pc, out, k90, t = b[i]["close"], b[i - 1]["close"], [], -(-90 // tf), b[i]["t"]
    flat = lambda j, v: [b[j]["t"], round(v, 2), t, round(v, 2)]                                    # noqa: E731
    hs, ls = max(range(d0, i), key=lambda j: b[j]["high"]), min(range(d0, i), key=lambda j: b[j]["low"])
    if i - hs >= k90 and c > b[hs]["high"]:
        out.append(("Day high break", "up", [flat(hs, b[hs]["high"])]))
    if i - ls >= k90 and c < b[ls]["low"]:
        out.append(("Day low break", "down", [flat(ls, b[ls]["low"])]))
    if d0:
        y = [x for x in b[:d0] if x["t"] // 86400 == b[d0 - 1]["t"] // 86400]
        yh, yl = max(x["high"] for x in y), min(x["low"] for x in y)
        if y[0]["t"] % 86400 == 33300:                       # only when all of yesterday is there
            if c > yh >= pc:
                out.append(("Yesterday's high break", "up", [flat(d0, yh)]))
            if c < yl <= pc:
                out.append(("Yesterday's low break", "down", [flat(d0, yl)]))
    k = d0 + 30 // tf
    if i > k and t % 86400 < 43200:
        oh, ol = max(x["high"] for x in b[d0:k]), min(x["low"] for x in b[d0:k])
        if c > oh >= pc:
            out.append(("Opening range break", "up", [flat(d0, oh)]))
        if c < ol <= pc:
            out.append(("Opening range break", "down", [flat(d0, ol)]))
    for p in range(max(3, 15 // tf), max(4, 45 // tf) + 1):  # a sharp run, a small pause, then on
        for q in range(max(3, 20 // tf), max(4, 40 // tf) + 1):
            s = i - p - q
            if s < d0:
                continue
            run, pause = b[s + p - 1]["close"] - b[s]["open"], b[s + p:i]
            hi, lo = max(x["high"] for x in pause), min(x["low"] for x in pause)
            if abs(run) < 0.003 * c or hi - lo > 0.5 * abs(run):
                continue
            if run > 0 and c > hi >= pc or run < 0 and c < lo <= pc:
                return out + [("Bull flag" if run > 0 else "Bear flag", "up" if run > 0 else "down", [flat(s + p, hi), flat(s + p, lo)])]
    return out


def marks(rows: list, tf: int, upto: int, e: dict, cache: dict) -> list:
    """Patterns on the closed tf-minute candles of the last two days. rows = [[epoch, o, h, l, c]], upto = epoch now."""
    P, by = pattern_rules(), {}
    for t, o, h, lo, c in rows:
        k = t - (t % 86400 - 33300) % (tf * 60)                  # candles start at 9:15, as in Kite
        x = by.get(k)
        by[k] = {"t": k, "open": o, "high": h, "low": lo, "close": c} if not x else \
            dict(x, high=max(x["high"], h), low=min(x["low"], lo), close=c)
    b = [by[k] for k in sorted(by) if k + tf * 60 <= upto]
    days = sorted({x["t"] // 86400 for x in b})[-2:]
    lo_m, hi_m = float(e.get("OITR_CANDLE_MIN") or 1.2), float(e.get("OITR_CANDLE_MAX") or 2)
    out, seen, last_turn, broke, big = [], set(), {}, 0, {}
    for i in range(6, len(b)):
        if b[i]["t"] // 86400 not in days:
            continue
        key = (tf, b[i]["t"], tuple(b[i].values()))
        if key not in cache:
            j0 = max(0, i - 70)
            w, wi = b[j0:i + 1], i - j0
            found = [(n, s, "", None) for n, s, _ in P["candle_patterns"](w, wi)]
            for n, s, d, k in P["chart_patterns"](w, wi, {}):
                found.append((n, s, d, (json.dumps([k[0], *(w[x]["t"] if isinstance(x, int) else x for x in k[1:])]),
                                        pattern_lines(w, wi, k))))
            bot = None
            if tf == 3:
                d = dt.datetime.fromtimestamp(b[i]["t"], dt.timezone.utc).replace(tzinfo=None)
                bars = [(dt.datetime.fromtimestamp(r[0], dt.timezone.utc).replace(tzinfo=None), *r[1:5]) for r in rows
                        if r[0] < b[i]["t"] + 180]
                bot = bot_rules()["candle3"](bars, d.date(), d.hour * 60 + d.minute + 2)
            cache[key] = (found, bot, squeeze(b, i, tf), big_break(b, i, tf) if tf > 3 else None, weak_marks(b, i, tf) if tf > 3 else [])
        found, bot, sq, bb, weak = cache[key]
        m = {"t": b[i]["t"], "names": [], "side": "neutral", "bot": False, "note": "", "lines": []}
        for n, s, d, ch in found:
            if n in ("V-bottom", "Spike top"):                       # one mark per turn
                prev, last_turn[n] = last_turn.get(n, 0), b[i]["t"]
                if b[i]["t"] - prev <= 3 * tf * 60:
                    continue
            if ch:
                if ch[0] in seen:
                    continue
                seen.add(ch[0])
                m["lines"] += ch[1]
                m["note"] = d
            m["names"].append(n)
            m["side"] = s if s != "neutral" else m["side"]
        if bot and bot["side"]:
            if bot["label"] not in m["names"]:
                m["names"].insert(0, bot["label"])
            m["bot"] = lo_m <= bot["mult"] < hi_m
            m["side"] = "bull" if bot["side"] == "CE" else "bear"
            m["size"] = round(bot["mult"], 1)
        if sq and b[sq["start"]]["t"] > broke and (sq["state"] != "forming" or i == len(b) - 1):
            (_, vh, up), (_, vl, low), st = sq["up"], sq["lo"], sq["state"]
            m["sq"] = two_lines(b, i, sq)
            m["state"] = st
            m["names"].insert(0, {"up": "Squeeze breakout ↑", "down": "Squeeze breakdown ↓"}.get(st, "Squeeze forming"))
            m["note"] = f"range squeezed from {vh - vl:,.0f} to {up - low:,.0f} points · lines at {up:,.1f} and {low:,.1f}"
            if st != "forming":
                broke, m["side"] = b[i]["t"], "bull" if st == "up" else "bear"      # one mark per triangle
        new = []
        if bb and (tf > 5 or bb["name"] not in BIG):         # the big ones were tested on 10 and 15 min
            good = bb["name"] in BIG
            new.append((f"Big {bb['name']} {ARROW[bb['state']]}" if good else
                        f"{bb['name'].capitalize()} {ARROW[bb['state']]} (weak)", bb["state"], two_lines(b, i, bb), good))
        new += [(f"{n} {'↑' if st == 'up' else '↓'} (weak)", st, ln, False) for n, st, ln in weak]
        for n, st, ln, good in new:
            if b[i]["t"] - big.get(n, 0) < 3600:
                continue
            big[n] = b[i]["t"]
            if good or not m["names"]:
                m["side"] = "bull" if st == "up" else "bear"
            m["names"].insert(0 if good else len(m["names"]), n)
            if good:
                m["sq"] = m.get("sq", []) + ln
                m["note"] = m["note"] or f"lines at {ln[0][3]:,.1f} and {ln[-1][3]:,.1f}"
            else:
                m["lines"] += ln
                m["note"] = m["note"] or "no better than a coin flip in a one-year test"
        if m["names"]:
            out.append(m)
    return out


def plan(sym: str, now: dt.datetime, bars: list, rows: list, walls: list | None, feed: list, e: dict) -> dict:
    """The bot's three checks for one index in plain words. bars = [(datetime, o, h, l, c)], rows = oi_rows()."""
    R = bot_rules()
    num = lambda k, d: float(e.get(k) or d)                                                         # noqa: E731
    lo, hi, win = num("OITR_CANDLE_MIN", 1.2), num("OITR_CANDLE_MAX", 2), int(num("OITR_OI_WIN", 3))
    hm, m = now.strftime("%H:%M"), now.hour * 60 + now.minute
    word = {"CE": "bullish", "PE": "bearish"}
    step = lambda ok, text, side=None: {"ok": ok, "text": text, "side": side}                       # noqa: E731

    c = R["candle3"](bars, now.date(), m - 1) if bars else None
    good = bool(c and c["side"] and lo <= c["mult"] < hi)
    if not c:
        s1 = step(None, "No candle to read right now")
    elif not c["side"]:
        s1 = step(None, f"No strong candle yet. The {c['start']} candle is {c['mult']:.1f}× normal size")
    elif c["mult"] < lo:
        s1 = step(False, f"{c['label']} at {c['start']}, but small: {c['mult']:.1f}× normal, needs {lo:g}×", c["side"])
    elif c["mult"] >= hi:
        s1 = step(False, f"{c['label']} at {c['start']}, but too big: {c['mult']:.1f}× normal. The move may be over", c["side"])
    else:
        s1 = step(True, f"{c['label']} at {c['start']}, {c['mult']:.1f}× normal size", c["side"])

    k = ("time", "spot", "ce_chg", "pe_chg", "ce_prem", "pe_prem", "fut", "ce_oi", "pe_oi", "atm", "expiry")
    d = [dict(zip(k, r)) for r in rows]
    stale = not d or not 0 <= m - int(d[-1]["time"][:2]) * 60 - int(d[-1]["time"][3:]) <= 3
    sd, bear, bull = R["oi_side"](d, win) if d and not stale else (None, 0.0, 0.0)
    amt = f"bullish {bull:+,.0f}, bearish {bear:+,.0f} lots in {win} min"
    s2 = step(None, "No fresh OI yet") if stale else step(None, f"Not clear: {amt}") if not sd else \
        step(not good or sd == c["side"], f"{word[sd].capitalize()}: {amt}", sd)
    if good and not stale and sd != c["side"]:
        s2["ok"] = False

    side = c["side"] if good else sd
    spot, room = (d[-1]["spot"] if d else 0), num("OITR_WALL_PCT", 0.15)
    if not walls or not spot:
        s3 = step(None, "Walls not known yet")
    elif side:
        w = walls[0] if side == "CE" else walls[1]
        gap = (w - spot) * (1 if side == "CE" else -1)
        near = abs(w - spot) / spot * 100 < room
        s3 = step(not near, f"{'Call wall' if side == 'CE' else 'Put wall'} {w:,} is " +
                  ("too close: " if near else "") + f"{abs(gap):,.0f} points " + ("away" if gap >= 0 else "behind the price"))
    else:
        s3 = step(None, f"Call wall {walls[0]:,} above, put wall {walls[1]:,} below")

    exp = bool(d) and d[-1]["expiry"].split("+")[0] == str(now.date())
    clock = lambda v: (lambda x: f"{x[:-2].zfill(2)}:{x[-2:]}")(v.replace(":", ""))                 # noqa: E731
    frm = clock(e.get("OITR_FROM") or "0930")
    until = clock((e.get("OITR_EXPIRY_UNTIL") or "1430") if exp else (e.get("OITR_UNTIL") or "1500"))
    last = next((f for f in reversed(feed) if f["sym"] == sym and f["kind"] == "signal" and f["side"] == side), None)
    since = lambda f: m - int(f["time"][:2]) * 60 - int(f["time"][3:]) if f else 999               # noqa: E731
    ago, bought = since(last), bool(last) and "✓ BUY" in last.get("status", "")
    skip = next((f for f in reversed(feed) if f["sym"] == sym and f["kind"] == "skip" and f["side"] == side), None)
    opt = {"CE": "call (CE)", "PE": "put (PE)"}
    if e.get("OITR_ENTRY") != "candle":
        st, head, text = "closed", "The bot is not using candle + OI", "This page follows the candle + OI entry, which is switched off."
    elif not market_open(now):
        st, head, text = "closed", "Market is closed", f"The bot looks for trades from {frm}."
    elif hm < frm:
        st, head, text = "closed", f"The bot starts at {frm}", "The first minutes are too jumpy, so it only watches."
    elif hm > until:
        st, head, text = "closed", f"No new trades after {until}", "Today is expiry day, so it stops earlier." if exp else "It only manages open trades now."
    elif not c or stale:
        st, head, text = "wait", "Waiting for data", "The candle or the OI has not arrived yet."
    elif not good:
        st, head = "wait", "Waiting for a strong candle"
        text = f"OI is {word[sd]}. A strong {'bull' if sd == 'CE' else 'bear'} candle would complete the signal." if sd else \
            "OI is not clear either. Nothing to do."
    elif sd != c["side"]:
        st, head = "wait", f"Candle is {word[c['side']]}, OI does not agree"
        text = f"OI is {word[sd]}, so the bot stays out." if sd else "OI is not clear, so the bot stays out."
    elif s3["ok"] is False:
        st, head, text = "wait", f"{word[side].capitalize()}, but too close to a wall", "Price often turns at a wall, so the bot stays out."
    elif 0 <= ago <= 2 and not bought:
        st, head = side, f"{word[side].capitalize()}: candle and OI agree"
        text = f"The bot signalled a {opt[side]} at {last['time']} but did not buy: {last.get('status') or 'no order in the log yet'}."
    elif 0 <= since(skip) <= 1:
        st, head = side, f"{word[side].capitalize()}: candle and OI agree"
        text = f"The bot skipped it at {skip['time']}: {skip['text']}."
    elif 0 <= ago < num("OITR_CANDLE_COOLDOWN", 15):
        st, head = side, f"{word[side].capitalize()}: candle and OI agree"
        text = f"The bot {'bought' if bought else 'signalled'} a {opt[side]} at {last['time']}. It waits {num('OITR_CANDLE_COOLDOWN', 15):.0f} minutes between signals."
    else:
        st, head, text = side, f"{word[side].capitalize()}: candle and OI agree", f"This is the setup for a {opt[side]} buy."
    return {"state": st, "head": head, "text": text, "steps": [s1, s2, s3], "from": frm, "until": until}


# ───────────────────────── alerts: every bot push, with a plain label ─────────────────────────
def topics() -> dict:
    """ntfy topic → bot name, with the same defaults the bots use."""
    e = read_env(ROOT / ".env")
    pe = {**read_env(PULSE / ".env"), **read_env(PULSE / ".env.local")}
    out: dict = {}
    for t, n in ((e.get("OITR_TOPIC") or "oi-change-alert-index", "OI bot"), (e.get("GB_TOPIC"), "Gamma bot"),
                 (e.get("OI_NTFY_TOPIC"), "OI monitor"), (e.get("HAMMER_NTFY_TOPIC"), "Hammer scan"),
                 (pe.get("PULSE_NTFY_TOPIC") or "nifty-pulse", "NIFTY Pulse"),
                 (e.get("IOS_NTFY_TOPIC") or "index-oi-structure", "Index bot"), (e.get("NTFY_TOPIC"), "Bots")):
        if t and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t):
            out.setdefault(t, n)
    return out


LABELS = (  # first match wins; tested on the push title
    ("PATTERN", r"📐"),
    ("INFO", r"report|scorecard|\btest\b|update"),
    ("NOT BOUGHT", r"not bought|not placed|no buy|not filled"),
    ("WAIT", r"\bhunt\b|\btrap\b|says no|skipped|no trade|no chase|expired|cancelled|armed|^top:"),
    ("CHECK", r"⚠|failed|error|no stop loss|manually"),
    ("HOLD", r"riding|stop to entry|trailing"),
    ("SELL", r"\bexit(ed)?\b|\blot 1\b|\bstop\b|\btarget\b|\bhalf\b|\block\b|profit lock|booked|\bT1\b|square-off|closed|\bsell\b"),
    ("BLAST", r"\bblast\b"),
    ("SHORT", r"\bshort\b"),
    ("BUY", r"\bbuy\b|bought|order placed"),
)
GROUP = {"BUY": "buy", "BLAST": "buy", "SELL": "sell", "SHORT": "sell", "WAIT": "wait", "HOLD": "wait", "NOT BOUGHT": "wait",
         "CHECK": "check"}


def label(title: str) -> dict:
    lb = next((n for n, rx in LABELS if re.search(rx, title, re.I)), "INFO")
    sd = re.search(r"\b(CE|PE)\b", title)
    return {"label": lb, "group": GROUP.get(lb, "info"),
            "side": sd[1] if sd else "CE" if "↑" in title else "PE" if "↓" in title else ""}


def push_item(m: dict, names: dict) -> dict:
    t, bot = str(m.get("title") or ""), names.get(m.get("topic"), "Bots")
    text = str(m.get("message") or "")
    title = re.sub(r"^[^\w₹+]+", "", t) or text[:80]
    for rx, n in ((r"\bhunt\b|\btrap\b|\bblast\b", "Gamma bot"), (r"^chart|chart bot", "Chart bot"), (r"^cpr", "CPR + ADX")):
        if re.search(rx, title, re.I):
            bot = n
    bot = "Patterns" if "📐" in t else bot
    lb, prio = label(t), int(m.get("priority") or 3)
    sev = 0 if prio <= 2 or time.time() - m["time"] > 180 else 2 if lb["group"] in ("buy", "sell", "check") else 1
    return {"id": m["id"], "ts": m["time"], "sev": sev, "title": title[:200], "text": text[:3000], "bot": bot, "src": "ntfy", **lb}


# ───────────────────────── hub ─────────────────────────

class Hub:
    def __init__(self):
        self.clients: set = set()
        self.last: dict = {}
        self.kite = Kite()
        self.log = OiLog(ROOT / "oi_trend.log")
        self.px: dict = {}
        self.day_info: dict = {}
        self.peaks: dict = {}
        self.anchor: dict = {}
        self.fired: dict = {}
        self.alerts: list = self.load()
        self.ntfy_ok = False
        self.hist: dict = {}
        self.live: dict = {}
        self.jobs: set = set()
        self.pat_cache: dict = {}
        self.asked: dict = {}
        self.mark_sig: list | None = None
        self.day = ""
        self.fail: list = []
        self.wake = asyncio.Event()

    async def nap(self, sec: float) -> None:
        """Sleep, but wake at once when an app connects."""
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.wake.wait(), sec)

    def join(self, ws) -> None:
        self.clients.add(ws)
        self.wake.set()
        self.wake = asyncio.Event()

    async def send(self, t: str, d) -> None:
        self.last[t] = d
        msg = json.dumps({"t": t, "d": d}, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_text(msg), 5)
            except Exception:
                self.clients.discard(ws)

    @staticmethod
    def load() -> list:
        """The last 300 alerts, kept on disk so nothing sent while the app or this server was off is lost."""
        out = []
        if ALERT_FILE.exists():
            for x in ALERT_FILE.read_text(encoding="utf-8").splitlines()[-300:]:
                with contextlib.suppress(ValueError):
                    out.append(json.loads(x))
            tmp = ALERT_FILE.with_suffix(".tmp")
            tmp.touch(mode=0o600)
            tmp.write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in out), encoding="utf-8")
            tmp.replace(ALERT_FILE)
        else:
            ALERT_FILE.touch(mode=0o600)
        return out

    async def keep(self, a: dict) -> None:
        if any(x["id"] == a["id"] for x in self.alerts):
            return
        t = dt.datetime.fromtimestamp(a["ts"], IST)
        a.update(time=t.strftime("%H:%M"), day=str(t.date()))
        self.alerts = sorted(self.alerts + [a], key=lambda x: x["ts"])[-300:]
        with ALERT_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(a, ensure_ascii=False) + "\n")
        await self.send("alert", a)
        self.last.pop("alert", None)

    async def pushes(self) -> None:
        """Listens to the bots' own ntfy topics: the same messages the phone gets. It never publishes."""
        import websockets
        wait = 5
        while True:
            try:
                names = topics()
                ids = [a["id"] for a in self.alerts if a.get("src") == "ntfy"]
                async with websockets.connect(f"{NTFY}/{','.join(names)}/ws?since={ids[-1] if ids else '12h'}",
                                              open_timeout=15) as w:
                    self.ntfy_ok, wait = True, 5
                    async for raw in w:
                        m = json.loads(raw)
                        if m.get("event") == "message":
                            await self.keep(push_item(m, names))
            except Exception as ex:
                print("ntfy:", type(ex).__name__, flush=True)
            self.ntfy_ok = False
            await asyncio.sleep(wait)
            wait = min(wait * 2, 120)

    async def backup(self, key: str, sev: int, title: str, text: str, sym: str, side: str, lb: str) -> None:
        """A signal seen in the bot's log. Shown only if its push has not arrived (ntfy allows 250 a day)."""
        await asyncio.sleep(8)
        now = time.time()
        if not any(a.get("src") == "ntfy" and now - a["ts"] < 150 and sym in a["title"] and a.get("side") == side
                   for a in self.alerts):
            await self.alert(key, sev, title, text, lb=lb, side=side, bot="OI bot")

    async def alert(self, key: str, sev: int, title: str, text: str, gap: int = 1800, lb: str = "CHECK", side: str = "",
                    bot: str = "Terminal") -> None:
        """One alert per key every `gap` seconds."""
        if time.time() - self.fired.get(key, 0) < gap:
            return
        self.fired[key] = time.time()
        await self.keep({"id": secrets.token_hex(4), "ts": int(time.time()), "sev": sev, "title": title, "text": text, "bot": bot,
                         "src": "terminal", "label": lb, "group": GROUP.get(lb, "info"), "side": side})

    def new_day(self) -> None:
        d = str(now_ist().date())
        if d != self.day:
            self.day, self.fired, self.peaks, self.anchor, self.hist = d, {}, {}, {}, {}

    # —— loops ——
    async def ticks(self) -> None:
        r = aioredis.Redis(decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        prev = None
        while True:
            await asyncio.sleep(1)
            if not self.clients:
                continue
            try:
                raw = await r.mget([f"tick:{v[0]}" for v in INDEX.values()] + ["ticker:status"])
                for n, x in zip(INDEX, raw):
                    if x:
                        self.px[n] = float(json.loads(x)["ltp"])
                st = json.loads(raw[-1]) if raw[-1] else {}
                live = bool(st) and (dt.datetime.now(IST) - dt.datetime.fromisoformat(st["last_ping"])).total_seconds() < 90
            except Exception:
                live = False
            t = now_ist()
            if live and market_open(t):                                  # the newest minutes, until Kite has them
                ep = int(t.replace(second=0, microsecond=0, tzinfo=dt.timezone.utc).timestamp())
                for n in ("NIFTY", "SENSEX"):
                    if p := self.px.get(n):
                        b = self.live.setdefault(n, {})
                        o = b.get(ep)
                        b[ep] = [o[0], max(o[1], p), min(o[2], p), p] if o else [p] * 4
                        for old in [x for x in b if x < ep - 900]:
                            del b[old]
            d = {"px": {n: dict(self.day_info.get(n, {}), ltp=self.px.get(n) or self.day_info.get(n, {}).get("ltp"))
                        for n in (*INDEX, "VIX")},
                 "feed": live, "open": market_open(t), "now": t.strftime("%H:%M:%S"), "min": t.strftime("%Y-%m-%dT%H:%M")}
            if d != prev:
                await self.send("tick", d)
                prev = d

    async def quotes(self) -> None:
        while True:
            if self.clients:
                try:
                    q = await asyncio.to_thread(self.kite.get, "/quote/ohlc", [("i", v[1]) for v in INDEX.values()] + [("i", VIX)])
                    for n, k in [(n, v[1]) for n, v in INDEX.items()] + [("VIX", VIX)]:
                        if k in q:
                            o = q[k]["ohlc"]
                            self.day_info[n] = {"ltp": q[k]["last_price"], "prev": o["close"], "open": o["open"],
                                                "high": o["high"], "low": o["low"]}
                    self.last.pop("kite_err", None)
                except Exception as ex:
                    await self.send("kite_err", str(ex)[:160])
            await self.nap(15 if market_open() else 60)

    async def oi(self) -> None:
        sig, first = None, True
        while True:
            self.new_day()
            try:
                day = last_day()
                new = await asyncio.to_thread(self.log.poll, day)
                if first:                                    # the server has just started: that is history, not news
                    first, new = False, []
                if new:
                    for f in new[-5:]:
                        if f["kind"] == "skip" or not market_open() or day != self.day or not self.recent(f["time"]):
                            continue
                        bought = "✓ BUY" in f.get("status", "")
                        if f["kind"] == "signal":
                            job = self.backup(f"sig|{f['time']}|{f['title']}", 2 if bought else 1,
                                              ("Bought " if bought else "Signal, not bought: ") + f["title"],
                                              f"₹{f['prem']:g} · " + (f.get("status") or f["text"]), f["sym"], f["side"],
                                              "BUY" if bought else "NOT BOUGHT")
                        else:
                            job = self.backup(f"exit|{f['time']}|{f['title']}", 2, f["title"], f["text"], f["sym"], f["side"], "SELL")
                        t = asyncio.create_task(job)
                        self.jobs.add(t)
                        t.add_done_callback(self.jobs.discard)
                rows = {n: oi_rows(day, n) for n in ("NIFTY", "SENSEX")}
                s = (day, *(len(v) for v in rows.values()), len(self.log.feed), json.dumps(self.log.feed[-1:]))
                if s != sig:
                    sig = s
                    await self.send("oi", {"day": day, "today": day == self.day, "rows": rows, "levels": self.log.levels,
                                           "walls": self.log.walls, "bias": self.log.bias})
                    await self.send("feed", self.log.feed[-150:])
            except Exception as ex:
                print("oi loop:", repr(ex), flush=True)
            await asyncio.sleep(2)

    @staticmethod
    def recent(hm: str) -> bool:
        t = now_ist()
        with contextlib.suppress(ValueError):
            return abs(t.hour * 60 + t.minute - int(hm[:2]) * 60 - int(hm[3:])) <= 3
        return False

    def anchors(self) -> dict:
        """The nearest level on each side, held until the index closes in on a better one or breaks it."""
        if self.log.day != self.day:
            return {}
        for n, lv in self.log.levels.items():
            s, a = self.px.get(n), self.anchor.setdefault(n, {})
            if not s:
                continue
            dn = [x for x in lv if x[0] < s]
            up = [x for x in lv if x[0] > s]
            if dn and (not a.get("below") or max(dn)[0] > a["below"][0]):
                a["below"] = max(dn)
            if up and (not a.get("above") or min(up)[0] < a["above"][0]):
                a["above"] = min(up)
        return self.anchor

    async def positions(self) -> None:
        gtts, funds, n = [], None, 0
        while True:
            if self.clients:
                try:
                    net = (await asyncio.to_thread(self.kite.get, "/portfolio/positions"))["net"]
                    orders = await asyncio.to_thread(self.kite.get, "/orders")
                    if n % 5 == 0:
                        gtts = await asyncio.to_thread(self.kite.get, "/gtt/triggers")
                        funds = float((await asyncio.to_thread(self.kite.get, "/user/margins/equity"))["net"])
                    n += 1
                    d = build_positions(net, orders or [], gtts or [], funds, self.peaks, self.anchors(), self.px, now_ist())
                    await self.send("pos", d)
                    if market_open():
                        for row in d["rows"]:
                            for k, sev, txt in row["warn"]:
                                await self.alert(f"{k}|{row['ts']}|{txt if k == 'level' else ''}", sev, row["ts"], txt,
                                                 900 if k == "no_stop" else 3600)
                        for k, sev, txt in d["warns"]:
                            await self.alert(k, sev, "Rejected orders", txt)
                except Exception as ex:
                    await self.send("pos_err", str(ex)[:160])
                else:
                    self.last.pop("pos_err", None)
            await self.nap(4 if market_open() else 30)

    async def bots(self) -> None:
        while True:
            if self.clients:
                try:
                    b = bot_list(now_ist())
                    await self.send("bots", b)
                    for x in b:
                        if x["state"] == "late":
                            await self.alert(f"late|{x['id']}", 2, f"{x['name']} may have stopped",
                                             f"no log line for {x['age']:.0f} minutes")
                except Exception as ex:
                    print("bots loop:", repr(ex), flush=True)
            await self.nap(10)

    async def mood(self) -> None:
        """Passes on the reading mood.py writes every 15 minutes. The app itself hides an old one."""
        while True:
            with contextlib.suppress(OSError, ValueError):
                d = json.loads(MOOD_FILE.read_text())
                if d != self.last.get("mood"):
                    await self.send("mood", d)
            await self.nap(5)

    async def plans(self) -> None:
        """OI + Chart page: every 2 s, the same checks the bot makes once a minute."""
        while True:
            await self.nap(2)
            if not self.clients:
                continue
            out, now = {}, now_ist()
            try:
                e, day = read_env(ROOT / ".env"), str(now.date())
                ep = int(now.replace(second=0, microsecond=0, tzinfo=dt.timezone.utc).timestamp())
                for n in ("NIFTY", "SENSEX"):
                    rows = self.hist.get(n, (0, []))[1]
                    due = market_open(now) and now.second >= 8 and (not rows or rows[-1][0] < ep - 60)
                    if (due or not rows) and time.time() - self.asked.get(n, 0) > 20:
                        self.asked[n] = time.time()
                        with contextlib.suppress(Exception):             # no Kite: the live prices still fill the bars
                            rows = (await self.candles(n, 0))["rows"]
                    by = {x: v for x, v in self.live.get(n, {}).items() if not rows or x >= rows[-1][0]}
                    if rows and rows[-1][0] < ep:
                        by.pop(rows[-1][0], None)                        # Kite's own finished minute wins
                    bars = [(dt.datetime.fromtimestamp(r[0], dt.timezone.utc).replace(tzinfo=None), *r[1:5])
                            for r in rows if r[0] not in by] + \
                           [(dt.datetime.fromtimestamp(x, dt.timezone.utc).replace(tzinfo=None), *v) for x, v in sorted(by.items())]
                    mine = self.log.day == day
                    out[n] = plan(n, now, bars, oi_rows(day, n), self.log.walls.get(n) if mine else None,
                                  self.log.feed if mine else [], e)
            except Exception as ex:
                out = {"err": str(ex)[:160]}
            if out != self.last.get("plan"):
                await self.send("plan", out)
            try:
                sig = [(n, h[1][-1][0], len(h[1])) for n, h in self.hist.items() if h[1]]
                if sig != self.mark_sig:
                    self.mark_sig, up = sig, int(now.replace(tzinfo=dt.timezone.utc).timestamp())
                    await self.send("marks", await asyncio.to_thread(self.all_marks, up))
            except Exception as ex:
                print("marks:", repr(ex)[:200], flush=True)

    def all_marks(self, up: int) -> dict:
        e = read_env(ROOT / ".env")
        if sum(map(len, self.pat_cache.values())) > 12000:
            self.pat_cache.clear()
        return {n: {str(tf): marks([r for r in h[1] if r[0] < up - up % 60], tf, up, e, self.pat_cache.setdefault(n, {}))
                    for tf in (3, 5, 10, 15)} for n, h in list(self.hist.items())}

    async def candles(self, sym: str, keep: float | None = None) -> dict:
        t, rows = self.hist.get(sym, (0, []))
        if time.time() - t > (keep if keep is not None else 120 if market_open() else 900):
            n = now_ist()
            data = await asyncio.to_thread(self.kite.get, f"/instruments/historical/{INDEX[sym][0]}/minute", {
                "from": f"{n.date() - dt.timedelta(days=6)} 09:15:00", "to": n.strftime("%Y-%m-%d %H:%M:%S")})
            rows = [[int(dt.datetime.fromisoformat(c[0][:19]).replace(tzinfo=dt.timezone.utc).timestamp()), *c[1:5]]
                    for c in data["candles"]][-1500:]
            self.hist[sym] = (time.time(), rows)
        return {"sym": sym, "rows": rows}


HUB = Hub()


def key() -> str:
    if not KEY_FILE.exists():
        KEY_FILE.touch(mode=0o600)
        KEY_FILE.write_text(secrets.token_urlsafe(32))
    return KEY_FILE.read_text().strip()


async def ws_app(ws: WebSocket) -> None:
    await ws.accept()
    HUB.fail = [t for t in HUB.fail if time.time() - t < 60]
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        good = len(HUB.fail) < 10 and hmac.compare_digest(str(first.get("key", "")).encode(), key().encode())
    except Exception:
        good = False
    if not good:
        HUB.fail.append(time.time())
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps({"t": "denied", "d": "wrong key"}))
            await ws.close(4401)
        return
    await ws.send_text(json.dumps({"t": "hello", "d": {"version": VERSION, "alerts": HUB.alerts}}, ensure_ascii=False))
    for t, d in list(HUB.last.items()):
        await ws.send_text(json.dumps({"t": t, "d": d}, ensure_ascii=False))
    HUB.join(ws)
    try:
        while True:
            m = json.loads(await ws.receive_text())
            op, res = m.get("op"), None
            try:
                if op == "candles" and m.get("sym") in INDEX:
                    res = {"t": "candles", "d": await HUB.candles(m["sym"])}
                elif op == "stop_all":
                    did = await asyncio.to_thread(stop_all)
                    print(now_ist(), "STOP ALL:", did, flush=True)
                    res = {"t": "did", "d": did}
                elif op == "resume_oi" and m.get("confirm") == "RESUME":
                    did = await asyncio.to_thread(resume_oi)
                    print(now_ist(), "RESUME:", did, flush=True)
                    res = {"t": "did", "d": did}
                elif op == "ping":
                    res = {"t": "pong", "d": 0}
            except Exception as ex:
                res = {"t": "op_err", "d": {"op": op, "why": str(ex)[:200]}}
            if res:
                await ws.send_text(json.dumps(res, ensure_ascii=False))
            if op in ("stop_all", "resume_oi"):
                await HUB.send("bots", bot_list(now_ist()))
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        HUB.clients.discard(ws)


async def health(_):
    return JSONResponse({"app": "marketpulse-terminal", "version": VERSION})


@contextlib.asynccontextmanager
async def life(_):
    key()
    tasks = [asyncio.create_task(f()) for f in (HUB.ticks, HUB.quotes, HUB.oi, HUB.positions, HUB.bots, HUB.plans, HUB.pushes, HUB.mood)]
    yield
    for t in tasks:
        t.cancel()


app = Starlette(routes=[Route("/health", health), WebSocketRoute("/ws", ws_app)], lifespan=life)

if __name__ == "__main__":
    import uvicorn
    host = os.environ.get("MPT_HOST", "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        raise SystemExit("refusing to listen on every address — set MPT_HOST to the Tailscale address")
    uvicorn.run(app, host=host, port=int(os.environ.get("MPT_PORT", "8765")), log_level="warning", ws_max_size=65536)
