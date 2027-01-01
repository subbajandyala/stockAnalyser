"""Checks that need no network: python -m unittest terminal/server/test_server.py"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import unittest

T = pathlib.Path(tempfile.mkdtemp())
for k, d in (("MPT_ROOT", "r"), ("MPT_PULSE", "p"), ("MPT_IOS", "i")):
    (T / d).mkdir()
    os.environ[k] = str(T / d)
os.environ["MPT_KEY_FILE"] = str(T / "key")
os.environ["MPT_ALERTS"] = str(T / "alerts.jsonl")
os.environ["MPT_MOOD"] = str(T / "mood.json")
os.environ["MPT_NTFY"] = "ws://127.0.0.1:9"        # nothing listens there
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np  # noqa: E402

import mood as M  # noqa: E402
import server as S  # noqa: E402

LOG = """===== OI trend 2026-12-29 (Tuesday) =====
🔴 BUY PE — NIFTY 1 PE (2027-01-05) @ ₹1  [OLD] · 5 lots
===== OI trend 2026-12-30 (Wednesday) =====
[10:32] NIFTY 25390.0 · NEUTRAL (diff +9%) · CE chg +1
   NIFTY spot 25,390.0 (+1.0 1m) · ATM 25400 CE ₹1 PE ₹2 · walls CE 25500 (+110) / PE 25300 (-90)
   levels: below BC/P/TC 25,283 (-108) · ST5 25,227 (-163) | above R1/PDH 25,425 (+35) · CE wall/PD CE wall 25,500 (+110)
  SENSEX CANDLE PE skipped: NIFTY trade running — one at a time
[10:33] SENSEX 82650.0 · BULLISH (diff +21%) · CE chg +1
[10:33] NIFTY PE 25400 PE (2027-01-05): not bought — dropped, next alert can trade
🔴 BUY PE — NIFTY 25400 PE (2027-01-05) @ ₹121.45  [CANDLE] · 5 lots
type: x
why: Strong bear candle 10:30 (1.3× normal)
stop: index above 25438 (R1/PDH) · premium ₹109.3 (−10%)
no order — funds ₹1,239 < 1 lot (65 × ₹122.05 = ₹7,933)
[12:20:39] fast: 💰 LOT 1 PE — NIFTY 25250 PE (2027-01-05) · exit 2 lots
entry 12:03 ₹140.35 → now ₹152.6 (+9%)
why: premium up 9%
order ✓ SELL NIFTY2710525250PE 130 @ ₹152.3
"""


def pos(ts, q, avg, ltp, product="NRML", ex="NFO"):
    return dict(tradingsymbol=ts, quantity=q, average_price=avg, last_price=ltp, pnl=(ltp - avg) * q, product=product, exchange=ex)


class Tests(unittest.TestCase):
    def test_log(self):
        p = T / "r" / "oi_trend.log"
        raw = LOG.encode()
        p.write_bytes(raw[:700])                             # cut in the middle of a line, as when the bot is writing
        L = S.OiLog(p)
        L.poll("2026-12-30")
        p.write_bytes(raw)
        L.poll("2026-12-30")
        self.assertEqual([f["kind"] for f in L.feed], ["skip", "signal", "exit"])
        skip, sig, ex = L.feed
        self.assertEqual((skip["time"], skip["text"]), ("10:33", "NIFTY trade running — one at a time"))
        self.assertEqual((sig["prem"], sig["time"], sig["strike"], sig["side"]), (121.45, "10:33", "25400", "PE"))
        self.assertTrue(sig["status"].startswith("no order — funds") and sig["text"].startswith("Strong bear"))
        self.assertEqual((ex["time"], ex["title"]), ("12:20", "LOT 1 · NIFTY 25250 PE (2027-01-05)"))
        self.assertIn("+9%", ex["text"])
        self.assertEqual(L.levels["NIFTY"], [[25283, "BC/P/TC"], [25227, "ST5"], [25425, "R1/PDH"], [25500, "CE wall/PD CE wall"]])
        self.assertEqual(L.walls["NIFTY"], [25500, 25300])

    def test_warnings(self):
        now, peaks = dt.datetime(2026, 12, 30, 11, 0), {}
        lv = {"NIFTY": {"below": [25425, "R1"], "above": [25500, "wall"]}}
        net = [pos("NIFTY2710525400CE", 130, 100, 120), pos("RELIANCE", 5, 10, 11, "CNC", "NSE")]
        f = lambda o=(), g=(), spot=25450: {w[0] for w in S.build_positions(net, list(o), list(g), 1.0, peaks, lv,  # noqa: E731
                                                                            {"NIFTY": spot}, now)["rows"][0]["warn"]}
        self.assertEqual(f(), {"no_stop"})
        sl = dict(tradingsymbol="NIFTY2710525400CE", status="TRIGGER PENDING", transaction_type="SELL", order_type="SL",
                  trigger_price=90, pending_quantity=130)
        self.assertEqual(f([sl]), set())
        self.assertEqual(f([dict(sl, pending_quantity=65)]), {"part_stop"})
        gtt = dict(status="active", orders=[dict(transaction_type="SELL", quantity=130)],
                   condition=dict(tradingsymbol="NIFTY2710525400CE", trigger_values=[90, 150], last_price=120))
        self.assertEqual(f(g=[gtt]), set())
        self.assertEqual(f([sl], spot=25400), {"level"})
        net[0]["last_price"] = 100.0
        self.assertEqual(f([sl]), {"giveback"})              # 120 → 100
        net[0]["last_price"] = 88.0
        self.assertEqual(f([sl]), {"loss"})
        r = S.build_positions([pos("NIFTY2710525400CE", -65, 100, 90)], [], [], 0, {}, {}, {}, dt.datetime(2027, 1, 5, 15, 10))
        self.assertEqual({w[0] for w in r["rows"][0]["warn"]}, {"short", "expiry"})
        rej = [dict(tradingsymbol="A", transaction_type="SELL", status="REJECTED", status_message="Insufficient funds",
                    order_timestamp="2026-12-29 15:1%d:00" % i) for i in range(4)]
        r = S.build_positions([], rej, [], 0, {}, {}, {}, now)
        self.assertEqual((r["n_rejected"], r["rejected"][0]["n"], len(r["warns"])), (4, 4, 1))

    def test_expiry(self):
        d = dt.date(2026, 12, 30)
        self.assertEqual(S.expiry_of("NIFTY2710525200PE", d), dt.date(2027, 1, 5))
        self.assertEqual(S.expiry_of("NIFTY26O0625200PE", d), dt.date(2026, 10, 6))
        self.assertIsNone(S.expiry_of("SENSEX26DEC82500CE", d))
        p = T / "r/data/oitrend"
        p.mkdir(parents=True, exist_ok=True)
        (p / "instr_2026-12-31.json").write_text(json.dumps(
            {"_fut": {}, "_v": 2, "SENSEX": {"2026-12-31": [{"ts": "SENSEX26DEC82500CE"}]}}))
        S._expiry_cache.clear()
        self.assertEqual(S.expiry_of("SENSEX26DEC82500CE", d), dt.date(2026, 12, 31))
        S._expiry_cache.clear()

    def test_stop_resume(self):
        env, pl = T / "r" / ".env", T / "p" / ".env.local"
        base = "# c\nKITE_API_KEY=abc=1\nOITR_AUTO_TRADE=1\nKITE_AUTO_TRADE=0\nOI_AUTO_TRADE=1\n"
        env.write_text(base)
        env.chmod(0o600)
        pl.write_text("PULSE_MODE=live\nPULSE_CONFIRM_LIVE=1\nPULSE_MAX_LOTS=1\n")
        self.assertEqual(len(S.stop_all()), 3)
        e = S.read_env(env)
        self.assertEqual((e["OITR_AUTO_TRADE"], e["OITR_MAX_ORDERS"], e["OI_AUTO_TRADE"], e["KITE_API_KEY"]), ("1", "0", "0", "abc=1"))
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        self.assertEqual(S.read_env(pl)["PULSE_MODE"], "paper")
        self.assertEqual(S.bot_list(dt.datetime(2026, 12, 30, 11))[0]["orders"], "stopped")
        self.assertEqual(S.stop_all(), ["Nothing was on"])
        S.resume_oi()
        self.assertEqual(env.read_text(), base.replace("OI_AUTO_TRADE=1", "OI_AUTO_TRADE=0").replace("OITR_AUTO_TRADE=0", "OITR_AUTO_TRADE=1"))


class FakeKite:
    """Made-up account. A test never talks to Kite."""
    def get(self, path, params=None):
        if path == "/quote/ohlc":
            return {v[1]: {"last_price": 100.0, "ohlc": {"open": 99, "high": 101, "low": 98, "close": 99}} for v in S.INDEX.values()}
        if path == "/portfolio/positions":
            return {"net": [pos("NIFTY27JAN25000CE", 65, 100, 80)]}
        if path == "/user/margins/equity":
            return {"net": 1234.5}
        if path.startswith("/instruments/historical"):
            return {"candles": [["2026-12-30T09:15:00+0530", 1, 2, 0.5, 1.5, 10]]}
        return []


class FakeRedis:
    def __init__(self, **_):
        pass

    async def mget(self, keys):
        now = dt.datetime.now(S.IST).isoformat()
        return [json.dumps({"ltp": 25000}) for _ in keys[:-1]] + [json.dumps({"last_ping": now})]


class Wire(unittest.TestCase):
    def test_app_and_server_talk(self):
        import uvicorn
        import websockets
        S.HUB.kite = FakeKite()
        S.aioredis.Redis = FakeRedis
        (T / "r/.env").write_text("SECRET=keep\nOITR_AUTO_TRADE=1\n")

        async def go():
            srv = uvicorn.Server(uvicorn.Config(S.app, host="127.0.0.1", port=0, log_level="error"))
            task = asyncio.create_task(srv.serve())
            while not srv.started:
                await asyncio.sleep(0.05)
            url = f"ws://127.0.0.1:{srv.servers[0].sockets[0].getsockname()[1]}/ws"
            async with websockets.connect(url) as w:
                await w.send(json.dumps({"key": "wrong"}))
                self.assertEqual(json.loads(await w.recv())["t"], "denied")
            got = {}
            async with websockets.connect(url) as w:
                async def want(t, ok=lambda d: True):
                    while True:
                        m = json.loads(await asyncio.wait_for(w.recv(), 65))
                        got[m["t"]] = m["d"]
                        if m["t"] == t and ok(m["d"]):
                            return m["d"]
                await w.send(json.dumps({"key": S.key()}))
                await want("hello")
                await want("tick", lambda d: d["feed"] and d["px"]["NIFTY"]["ltp"] == 25000)
                await w.send(json.dumps({"op": "candles", "sym": "NIFTY"}))
                self.assertEqual((await want("candles"))["rows"][0][1:], [1, 2, 0.5, 1.5])
                await w.send(json.dumps({"op": "resume_oi"}))                     # no confirmation: must do nothing
                await w.send(json.dumps({"op": "stop_all"}))
                self.assertIn("no new buys", (await want("did"))[0])
                await want("bots", lambda d: d[0]["orders"] == "stopped")
                p = got.get("pos") or await want("pos")
                self.assertIn("no stop loss", [x[2] for x in p["rows"][0]["warn"]])
                self.assertEqual(p["funds"], 1234.5)
            self.assertIn("SECRET=keep", (T / "r/.env").read_text())
            self.assertIn("OITR_MAX_ORDERS=0", (T / "r/.env").read_text())
            srv.should_exit = True
            await task
        asyncio.run(go())


class Alerts(unittest.TestCase):
    def test_labels(self):
        for title, want, side in (
                ("🟢 NIFTY BUY CE — candle + OI", "BUY", "CE"), ("⚪ NOT BOUGHT — SENSEX PE signal", "NOT BOUGHT", "PE"),
                ("⚠️ 🔴 NIFTY BUY PE — candle + OI", "CHECK", "PE"), ("💰 LOT 1 NIFTY PE — +9% · 2 of 5 lots", "SELL", "PE"),
                ("❌ STOP SENSEX CE — -10%", "SELL", "CE"), ("🔒 LOCK NIFTY CE — +12%", "SELL", "CE"), ("⏰ EXIT NIFTY PE — +2%", "SELL", "PE"),
                ("📈 NIFTY CE riding — passed R1", "HOLD", "CE"), ("🎯 SENSEX HUNT ON — CE sellers (x)", "WAIT", "CE"),
                ("❎ SENSEX CE trap hunt FAILED", "WAIT", "CE"), ("💥 SENSEX GAMMA BLAST ↓ — 82000 PE 2.1×", "BLAST", "PE"),
                ("📋 OI trend report 30 Dec", "INFO", ""), ("OI monitor 10:15: 3 update(s)", "INFO", ""),
                ("CPR+ADX SHORT: TCS ▼ | ★★", "SHORT", ""), ("CPR+ADX STRONG BUY: INFY ▲", "BUY", ""),
                ("Chart Bot: NIFTY has NO stop loss", "CHECK", ""), ("Chart Auto-Trade NOT PLACED: NIFTY", "NOT BOUGHT", ""),
                ("NIFTY Pulse: CE armed", "WAIT", "CE"), ("IOS NIFTY EXIT WIN", "SELL", ""), ("⚠️ OI trend orders failed", "CHECK", "")):
            got = S.label(title)
            self.assertEqual((got["label"], got["side"]), (want, side), title)

    def test_kept_once_and_after_restart(self):
        m = {"id": "abc", "time": int(S.time.time()), "topic": "t", "title": "🟢 NIFTY BUY CE — x", "message": "a\nb"}

        async def go():
            h = S.Hub()
            await h.keep(S.push_item(m, {"t": "OI bot"}))
            await h.keep(S.push_item(m, {"t": "OI bot"}))
            return h
        n = len(S.Hub().alerts)
        self.assertEqual(len(asyncio.run(go()).alerts), n + 1)
        a = S.Hub().alerts[-1]
        self.assertEqual((a["title"], a["bot"], a["label"], a["sev"]), ("NIFTY BUY CE — x", "OI bot", "BUY", 2))


BOT = pathlib.Path("/root/stockAnalyser/scripts/oi_trend_bot.py")


@unittest.skipUnless(BOT.exists() and "def candle3(" in BOT.read_text(), "needs the installed bot")
class Plan(unittest.TestCase):
    E = {"OITR_ENTRY": "candle"}

    def go(self, last, bull, bear, wall=25500, at="10:05", feed=()):
        (T / "r/scripts").mkdir(exist_ok=True)
        (T / "r/scripts/oi_trend_bot.py").write_text(BOT.read_text())
        day, bars = dt.datetime(2026, 12, 30), []
        for d in (day - dt.timedelta(days=1), day):
            for i in range(555, 930 if d < day else 603):
                bars.append((d + dt.timedelta(minutes=i), 25000, 25005, 24995, 25000))
        t = day + dt.timedelta(minutes=603)
        bars += [(t, *last), (t + dt.timedelta(minutes=1), last[3], last[3], last[3], last[3])]
        rows = [[f"10:0{i}", 25010, bear * (i == 5), bull * (i == 5), 0, 0, 0, 4e5, 4e5, 25000, "2027-01-05"] for i in range(6)]
        return S.plan("NIFTY", day + dt.timedelta(hours=int(at[:2]), minutes=int(at[3:])), bars, rows, [wall, 24500], list(feed), self.E)

    BULL = (25000, 25014, 25000, 25013)

    def test_states(self):
        self.assertEqual(self.go(self.BULL, 9000, 500)["state"], "CE")
        self.assertEqual([s["ok"] for s in self.go(self.BULL, 9000, 500)["steps"]], [True, True, True])
        self.assertIn("does not agree", self.go(self.BULL, 500, 9000)["head"])
        self.assertIn("not clear", self.go(self.BULL, 5000, 4900)["text"])
        self.assertIn("too close", self.go(self.BULL, 9000, 500, wall=25030)["head"])
        self.assertIn("Waiting for a strong", self.go((25000, 25005, 24995, 25000), 9000, 500)["head"])
        sig = {"sym": "NIFTY", "kind": "signal", "side": "CE", "time": "10:00", "status": "order ✓ BUY 1 lot"}
        no = dict(sig, time="10:04", status="no order — funds ₹1 < 1 lot")
        old = dict(no, time="09:55")
        self.assertIn("signalled a call (CE) at 09:55. It waits 15", self.go(self.BULL, 9000, 500, feed=[old])["text"])
        skip = dict(sig, kind="skip", time="10:05", text="SENSEX trade running")
        self.assertIn("did not buy: no order — funds", self.go(self.BULL, 9000, 500, feed=[no])["text"])
        self.assertIn("skipped it at 10:05: SENSEX trade", self.go(self.BULL, 9000, 500, feed=[skip])["text"])
        self.assertIn("bought a call", self.go(self.BULL, 9000, 500, feed=[sig])["text"])
        self.assertEqual(self.go(self.BULL, 9000, 500, at="16:00")["state"], "closed")


class Squeeze(unittest.TestCase):
    """Falling highs and rising lows from 9:15, then a close outside."""

    def rows(self, end, n=20):
        t0, out = 1798588800 // 86400 * 86400 + 33300, []
        for i in range(n):
            hi, lo = 25150 - 2.4 * i, 25045 + 1.2 * i
            c = end if i == n - 1 else lo + 5 if i % 2 else hi - 5
            out += [[t0 + i * 600 + m * 60, c, max(c, hi if i % 2 == 0 else c), min(c, lo if i % 2 else c), c] for m in range(10)]
        return out

    def names(self, end, **k):
        r = self.rows(end, **k)
        return [(m["t"], m["names"][0], m["sq"]) for m in S.marks(r, 10, r[-1][0] + 60, {}, {}) if "sq" in m]

    def test_states(self):
        self.assertEqual([x[1] for x in self.names(25130)], ["Squeeze breakout ↑"])
        self.assertEqual([x[1] for x in self.names(25050)], ["Squeeze breakdown ↓"])
        self.assertEqual([x[1] for x in self.names(25085)], ["Squeeze forming"])
        self.assertEqual(self.names(25085, n=12), [])                       # under 2.5 hours: nothing yet
        up, low = self.names(25130)[0][2]
        self.assertGreater(up[1], up[3])
        self.assertLess(low[1], low[3])

    def test_candles_start_at_9_15(self):
        self.assertEqual({(m["t"] % 86400 - 33300) % 600 for m in S.marks(self.rows(25130), 10, 2 ** 31, {}, {})}, {0})


class PatternAlerts(unittest.TestCase):
    def test_due(self):
        import pattern_alerts as A
        rows, st = Squeeze().rows(25130), {}
        end = rows[-1][0] + 60
        ask = lambda up: A.due(A.found([r for r in rows if r[0] < up], up, {}), st, "NIFTY", up)      # noqa: E731
        first = ask(end - 600)
        self.assertEqual([x[2] for x in first], ["WAIT: squeeze forming"])
        st.update({x[0]: x[1] for x in first})
        self.assertEqual(ask(end - 600), [])                                  # never twice
        hit = ask(end)
        self.assertIn(("BULLISH → CE: squeeze breakout ↑", "high"), [(x[2], x[4]) for x in hit])
        self.assertTrue(all("No order placed" in x[3] for x in hit))
        st.update({x[0]: x[1] for x in hit})
        self.assertEqual(ask(end + 300), [])
        self.assertEqual(ask(end + 900), [])                                  # too old to send

    def test_bearish(self):
        import pattern_alerts as A
        rows = Squeeze().rows(25050)
        up = rows[-1][0] + 60
        self.assertIn("BEARISH → PE: squeeze breakdown ↓", [x[2] for x in A.found(rows, up, {})])

    def test_label(self):
        x = S.push_item({"id": "1", "time": 0, "title": "📐 NIFTY BULLISH → CE: squeeze breakout ↑ 25,126", "topic": "x"}, {})
        self.assertEqual((x["label"], x["group"], x["bot"], x["side"]), ("PATTERN", "info", "Patterns", "CE"))



class Mood(unittest.TestCase):
    def data(self, days=60):
        rg, out = np.random.default_rng(5), {}
        for n, p in (("NIFTY", 25000.0), ("BANKNIFTY", 60000.0), ("VIX", 13.0)):
            rows = []
            for d in range(20000, 20000 + days):
                for m in range(375):
                    o, p = p, p * (1 + rg.normal() * 2e-4)
                    rows.append((d * 86400 + (555 + m) * 60, o, max(o, p) * 1.0001, min(o, p) * 0.9999, p))
            out[n] = np.array(rows)
        return out

    def test_future_candles_do_not_matter(self):
        m, a = json.loads((pathlib.Path(M.__file__).parent / "mood_model.json").read_text()), self.data()
        today = 20059
        full = M.reading(m, a, today, 120)
        cut = {n: x[x[:, 0] < today * 86400 + (555 + 120) * 60] for n, x in a.items()}
        self.assertEqual(full, M.reading(m, cut, today, 120))
        self.assertEqual(full["at"], "11:15")
        self.assertIn(full["grade"], range(5))

    def test_missing_candles_give_no_reading(self):
        m, a = json.loads((pathlib.Path(M.__file__).parent / "mood_model.json").read_text()), self.data()
        a["NIFTY"] = a["NIFTY"][a["NIFTY"][:, 0] < 20059 * 86400 + 600 * 60]
        for day in (20059, 20061):
            with self.assertRaises(ValueError):
                M.reading(m, a, day, 120)

    def test_server_passes_it_on(self):
        async def go():
            h = S.Hub()
            S.MOOD_FILE.write_text('{"grade": 2}')
            t = asyncio.create_task(h.mood())
            await asyncio.sleep(0.1)
            t.cancel()
            return h.last.get("mood")
        self.assertEqual(asyncio.run(go()), {"grade": 2})


if __name__ == "__main__":
    unittest.main()
