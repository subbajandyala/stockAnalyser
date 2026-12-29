"""
Gamma Trap Bot — expiry-day "seller trap" → gamma blast notifier. NOTIFY ONLY: this script places no orders.

Runs every minute from cron (Mon–Fri). It works only on an index's expiry day (the nearest option expiry is
today — normally NIFTY Tuesday, SENSEX Thursday; a holiday moves it). Other days it exits at once.

The idea (seller trap):
  On expiry day option sellers sit on the side where they collect the most time decay (theta). Sellers there
  also carry positions into the next expiry. Big players push the index into those sellers' strikes to hit
  their stop losses; the sellers cover in a rush and the cheap options (₹5–20) explode — the gamma blast.

Every minute (records from 09:16, signals GB_FROM 12:00 – GB_TO 15:20):
  · quotes the expiring options ATM ± GB_STRIKES (20) strikes, and the same strikes of the next expiry
  · per side (CE above spot, PE below):
      cheap strike  = nearest OTM strike with premium ≤ GB_CHEAP_NIFTY (10) / GB_CHEAP_SENSEX (20)
      seller theta  = premium × OI over the OTM strikes up to 2 strikes past the cheap strike. On expiry day an
                      OTM option's whole premium is time value that falls to 0 by 15:30 — that is the theta
                      the sellers of that side collect today. The side with more = MAIN TRAP.
      trap strike   = the strike with the most OI between ATM and the cheap strike (the sellers' wall)
      sellers adding = OI at the trap strike up since the first scan while its premium fell (writing);
      rollover       = the next expiry's OI at that strike up since the first scan
  · stages per side (CE trap → up blast, PE trap → down blast):
      🪤 TRAP SET   at GB_FROM: both sides, the main one marked (again only if the other side gets ≥ GB_FLIP_RATIO
                    (1.3) × the theta, ≤ 1 / 30 min, ≤ GB_MAX_FLIPS (2) a day, no hunt running)
      🎯 HUNT ON    index within GB_NEAR_PCT (0.25) % of the trap strike, or moved GB_MOVE_PCT (0.15) % towards
                    it in 10 min, and moving towards it now (GB_PUSH_PCT (0.04) % in 5 min) — and the "running"
                    option (the nearest strike that was cheap in the last GB_LOW_MIN (30) min) is
                    ≥ GB_HUNT_X (1.5) × its low of those minutes
      💥 GAMMA BLAST running option ≥ GB_BLAST_X (2) × that low, and the index crossed the trap strike (also a
                    wall that was the trap in the last GB_WALL_MIN (10) min) or the sellers there are covering
                    (trap-strike OI down ≥ GB_COVER_PCT (3) % in 5 min, premium up) · follow-ups at 3×, 5×, 10×
      ❎ FAILED      after HUNT/BLAST the index is back on the near side of the trap strike and the running
                    option gave back half its rise in this hunt → no new HUNT for 10 min; a BLAST that crosses
                    the wall is still pushed

Information only (not a trigger): OI+LTP over the last GB_OI_MIN (5) min on ATM ± 5 strikes — call/put writing,
buying, short covering, long unwinding with the lean (UP / DOWN / mixed) — and the futures (buildup / covering /
unwinding). On every minute line and on HUNT / BLAST / FAILED pushes.

Files: log → cron `>> gamma_trap.log`; minute quotes → data/gamma/<date>/<NAME>.csv; state.json.
Push: ntfy topic GB_TOPIC (default: OITR_TOPIC, then oi-change-alert-index).

  python scripts/gamma_trap_bot.py                      # one live scan (cron every minute)
  python scripts/gamma_trap_bot.py --dry-run --force --any-day   # test now on any day: no push, nothing saved
  python scripts/gamma_trap_bot.py --replay 2026-12-29  # re-run a recorded expiry day
  python scripts/gamma_trap_bot.py --test-push
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import pathlib
import sys

import requests

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from oi_trend_bot import INDEX, IST, cfg, env, kite_of  # noqa: E402  (small shared helpers)

ROOT = pathlib.Path(__file__).parent.parent
DATA = ROOT / "data" / "gamma"
REC_FROM, REC_TO = datetime.time(9, 16), datetime.time(15, 25)
COLS = ["time", "exp", "strike", "type", "ltp", "oi", "vol"]


# ───────────────────────── small helpers ─────────────────────────

def push(topic: str, title: str, body: str) -> bool:
    """ntfy push; 💥 at top priority. A refused push is logged (429 = the free 250 messages a day are used up)."""
    try:
        r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode(), timeout=10,
                          headers={"Title": title.encode(), "Priority": "max" if "💥" in title else "high",
                                   "Tags": "bar_chart"})
        if r.ok:
            return True
        print(f"⚠️ PUSH NOT DELIVERED ({r.status_code}): {title}")
    except Exception as ex:
        print(f"⚠️ PUSH NOT DELIVERED ({ex!r}): {title}")
    return False


def hm_min(a: str) -> int:
    h, m = a.split(":")
    return int(h) * 60 + int(m)


def cr(x: float) -> str:
    """₹ amount → '₹1.23 Cr' / '₹45.6 L'."""
    return f"₹{x / 1e7:.2f} Cr" if abs(x) >= 1e7 else f"₹{x / 1e5:.1f} L"


def lk(x: float) -> str:
    return f"{x / 1e5:.1f} L" if abs(x) >= 1e5 else f"{x:,.0f}"


def names_of(e: dict) -> list[str]:
    return [x.strip().upper() for x in (e.get("GB_SYMBOLS") or "NIFTY,SENSEX").split(",")
            if x.strip().upper() in INDEX]


def cheap_limit(e: dict, name: str) -> float:
    return cfg(e, f"GB_CHEAP_{name}", 20 if name == "SENSEX" else 10)


def expiry_instr(kite, today: datetime.date, names: list[str], any_day: bool = False) -> dict | None:
    """{name: {"cur": expiry, "next": expiry, "legs": [...]}} for names expiring today (any_day: the nearest
    expiry, for testing); cached for the day. Reuses the OI trend bot's instrument file of the day when it
    exists (the full instrument list is large for the 512 MB droplet); None = not ready yet, try next minute."""
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / f"instr_{today}{'_any' if any_day else ''}.json"
    if p.exists():
        return json.loads(p.read_text())
    by: dict = {}
    fut: dict = {}
    shared = ROOT / "data" / "oitrend" / f"instr_{today}.json"
    try:
        d = json.loads(shared.read_text()) if shared.exists() else {}
    except ValueError:
        d = {}                                                   # being written right now
    if all(n in d for n in names):
        for n in names:
            for x, legs in d[n].items():
                by.setdefault(n, {})[x] = [dict(l, ex=INDEX[n][0]) for l in legs]
            if d.get("_fut", {}).get(n):
                fut[n] = {"ts": d["_fut"][n]["ts"], "ex": d["_fut"][n]["ex"]}
    elif datetime.datetime.now(IST).time() < datetime.time(9, 21) and not any_day:
        return None                                              # let the OI trend bot load it first
    else:
        for ex in sorted({INDEX[n][0] for n in names}):
            for r in kite.instruments(ex):
                if r["name"] in names and r["instrument_type"] in ("CE", "PE") and r["expiry"] >= today:
                    by.setdefault(r["name"], {}).setdefault(str(r["expiry"]), []).append(
                        {"strike": float(r["strike"]), "type": r["instrument_type"], "ts": r["tradingsymbol"],
                         "ex": ex, "token": int(r["instrument_token"])})
                elif r["name"] in names and r["instrument_type"] == "FUT" and r["expiry"] >= today:
                    if r["name"] not in fut or str(r["expiry"]) < fut[r["name"]]["exp"]:
                        fut[r["name"]] = {"ts": r["tradingsymbol"], "ex": ex, "exp": str(r["expiry"])}
    out = {}
    for n, exps in by.items():
        ks = sorted(x for x in exps if x >= str(today))
        if len(ks) > 1 and (ks[0] == str(today) or any_day):
            out[n] = {"cur": ks[0], "next": ks[1], "fut": fut.get(n),
                      "legs": [dict(l, exp="cur") for l in exps[ks[0]]] + [dict(l, exp="next") for l in exps[ks[1]]]}
    p.write_text(json.dumps(out))
    for old in DATA.glob("instr_*.json"):
        if str(today) not in old.name:
            old.unlink()
    return out


# ───────────────────────── engine (same for live and replay) ─────────────────────────

def side_view(snap: dict, t: str, limit: float, step: float) -> dict | None:
    """The cheap strike, seller theta, trap strike of one side of the expiring chain."""
    spot, cur = snap["spot"], snap["cur"]
    sg = 1 if t == "CE" else -1
    otm = sorted((k for (k, tt) in cur if tt == t and sg * (k - spot) > 0), key=lambda k: abs(k - spot))
    cheap = next((k for k in otm if 0 < cur[(k, t)][0] <= limit), None)
    if cheap is None:
        return None
    reach = abs(cheap - spot)
    win = [k for k in otm if abs(k - spot) <= reach + 2 * step + 1e-6]
    theta = sum(cur[(k, t)][0] * cur[(k, t)][1] for k in win)
    trap = max((k for k in otm if abs(k - spot) <= reach + 1e-6), key=lambda k: cur[(k, t)][1])
    return {"cheap": cheap, "theta": theta, "trap": trap, "win": win}


CAT_NAME = {"cw": "call writing", "cb": "call buying", "csc": "call short covering", "clu": "call long unwinding",
            "pw": "put writing", "pb": "put buying", "psc": "put short covering", "pu": "put long unwinding"}
BULL = ("csc", "cb", "pw", "pu")                     # index-up readings; the rest are index-down readings


def oi_ltp(now: dict, past: dict, step: float, n: int = 5) -> dict:
    """OI + LTP over the last minutes on the expiring strikes ATM ± n: per strike OI change with its premium
    change → call/put writing, buying, short covering, long unwinding. {category: OI change size}."""
    spot = now["spot"]
    acc: dict = {}
    for (k, t), (p, oi, _v) in now["cur"].items():
        if abs(k - spot) > (n + 0.5) * step or (k, t) not in past["cur"]:
            continue
        p0, oi0, _ = past["cur"][(k, t)]
        doi, dp = oi - oi0, p - p0
        if not doi or not dp:
            continue
        c = ("cw" if dp < 0 else "cb") if doi > 0 else ("csc" if dp > 0 else "clu")
        if t == "PE":
            c = {"cw": "pw", "cb": "pb", "csc": "psc", "clu": "pu"}[c]
        acc[c] = acc.get(c, 0.0) + abs(doi)
    return acc


def oi_ltp_text(acc: dict, top: int = 3) -> str:
    if not acc:
        return "no OI change"
    best = sorted(acc.items(), key=lambda x: -x[1])[:top]
    up = sum(v for c, v in acc.items() if c in BULL)
    dn = sum(v for c, v in acc.items() if c not in BULL)
    lean = "UP" if up > 1.2 * dn else "DOWN" if dn > 1.2 * up else "mixed"
    return " · ".join(f"{CAT_NAME[c]} +{lk(v)}" for c, v in best) + f" → {lean}"


def fut_text(now: dict, past: dict) -> str:
    if "fut" not in now or "fut" not in past:
        return ""
    (p, oi), (p0, oi0) = now["fut"], past["fut"]
    if not oi - oi0 or not p - p0:
        return "futures flat"
    return "futures " + ("LONG BUILDUP" if p > p0 and oi > oi0 else "SHORT COVERING" if p > p0 else
                         "SHORT BUILDUP" if oi > oi0 else "LONG UNWINDING") + f" ({p - p0:+.1f})"


class Engine:
    def __init__(self, name: str, e: dict, st: dict, step: float):
        self.name, self.e, self.st, self.step = name, e, st, step
        self.limit = cheap_limit(e, name)
        self.frm = (e.get("GB_FROM") or "12:00")
        self.to = (e.get("GB_TO") or "15:20")

    def run(self, hist: list[tuple[str, dict]]) -> tuple[list, str]:
        """hist = [(hh:mm, snapshot)] up to now → (events [(title, lines)], log line)."""
        e, st, name = self.e, self.st, self.name
        hm, snap = hist[-1]
        spot, cur, nxt = snap["spot"], snap["cur"], snap["nxt"]
        base = hist[0][1]
        ago = lambda m: next((s for h, s in reversed(hist) if hm_min(hm) - hm_min(h) >= m), hist[0][1])  # noqa
        live = hm_min(self.frm) <= hm_min(hm) <= hm_min(self.to)
        events: list = []
        lows: dict = {"CE": {}, "PE": {}}                    # each strike's low over the last GB_LOW_MIN minutes
        for h, s in hist:
            if hm_min(hm) - hm_min(h) <= cfg(e, "GB_LOW_MIN", 30):
                for (k, t), (ltp, _oi, _v) in s["cur"].items():
                    if ltp > 0 and (k, t) in cur:
                        lows[t][k] = min(lows[t].get(k, ltp), ltp)
        views = {t: side_view(snap, t, self.limit, self.step) for t in ("CE", "PE")}
        p5 = ago(int(cfg(e, "GB_OI_MIN", 5)))
        self.oi_line = f"OI+LTP {hm_min(hm) - hm_min(next(h for h, s in hist if s is p5))}m: " + \
            oi_ltp_text(oi_ltp(snap, p5, self.step)) + (f" · {fut_text(snap, p5)}" if fut_text(snap, p5) else "")
        th = {t: (v["theta"] if v else 0.0) for t, v in views.items()}
        main = max(th, key=th.get) if any(th.values()) else None
        parts = []
        info: dict = {}
        for t in ("CE", "PE"):
            v = views[t]
            sg = 1 if t == "CE" else -1
            if not v:
                parts.append(f"{t}: no strike ≤ ₹{self.limit:g}")
                continue
            ss = st.setdefault("side", {}).setdefault(t, {"stage": "watch"})
            if ss["stage"] == "watch" or "trap" not in ss:       # frozen once a hunt starts
                # a wall the index has just broken stays the trap for GB_WALL_MIN — the chain's own trap strike
                # is always out of the money, so it jumps to the next strike the moment a wall breaks
                walls = [w for w in ss.get("walls", []) if 0 < hm_min(hm) - hm_min(w[0]) <= cfg(e, "GB_WALL_MIN", 10)]
                broke = [w[1] for w in walls if sg * (w[1] - spot) <= 0]
                ss["trap"] = broke[-1] if broke else v["trap"]
                ss["walls"] = walls + [[hm, v["trap"]]]
            trap = ss["trap"]
            tp, toi, _ = cur.get((trap, t), (0, 0, 0))
            bp, boi, _ = base["cur"].get((trap, t), (tp, toi, 0))
            writing = toi > boi and tp < bp
            n_now = nxt.get((trap, t), (0, 0, 0))[1]
            n_base = base["nxt"].get((trap, t), (0, n_now, 0))[1]
            roll = n_now - n_base
            dist = sg * (trap - spot)                        # > 0: trap not reached yet
            # the running option: the nearest strike of this side that was cheap since GB_FROM
            run_k, mult, run_p, run_low = None, 0.0, 0.0, 0.0
            low = lows[t]
            cands = [(k, low[k]) for k in low if cfg(e, "GB_MIN_LOW", 1) <= low[k] <= self.limit]
            if ss["stage"] in ("hunt", "blast") and (ss.get("run"), t) in cur and ss.get("low"):
                run_k, run_low = ss["run"], ss["low"]        # locked while hunting
            elif cands:
                run_k, run_low = min(cands, key=lambda c: abs(c[0] - spot))
            if run_k is not None:
                run_p = cur[(run_k, t)][0]
                mult = run_p / run_low if run_low else 0.0
                if ss["stage"] != "watch":
                    ss["peak"] = max(ss.get("peak", run_p), run_p)         # of this hunt only
            past5, past10 = ago(5), ago(10)
            moved = sg * (spot - past10["spot"])
            p5, oi5, _ = past5["cur"].get((trap, t), (tp, toi, 0))
            covering = oi5 > 0 and (oi5 - toi) / oi5 * 100 >= cfg(e, "GB_COVER_PCT", 3) and tp > p5
            vol_x = 0.0
            if run_k is not None:
                vols = [s["cur"].get((run_k, t), (0, 0, 0))[2] for h, s in hist if hm_min(hm) - hm_min(h) <= 16]
                d = [b - a for a, b in zip(vols, vols[1:]) if b >= a]
                if len(d) >= 3 and sum(d[:-1]):
                    vol_x = d[-1] / (sum(d[:-1]) / len(d[:-1]))
            info[t] = dict(v=v, trap=trap, tp=tp, toi=toi, writing=writing, roll=roll, dist=dist, run_k=run_k,
                           mult=mult, run_p=run_p, run_low=run_low, moved=moved, covering=covering, vol_x=vol_x)
            near = dist <= spot * cfg(e, "GB_NEAR_PCT", 0.25) / 100 or moved >= spot * cfg(e, "GB_MOVE_PCT", 0.15) / 100
            crossed = dist <= 0
            toward = sg * (spot - past5["spot"]) >= spot * cfg(e, "GB_PUSH_PCT", 0.04) / 100     # moving there now
            tag = "MAIN TRAP" if t == main else "other side"
            if live:
                stage = ss["stage"]
                # after FAILED: 10 min without a new HUNT — a real break of the wall (BLAST) is never held back
                cool = ss.get("fail_at") and hm_min(hm) - hm_min(ss["fail_at"]) < 10
                if stage in ("watch",) and run_k is not None and toward:
                    if mult >= cfg(e, "GB_BLAST_X", 2) and (crossed or (covering and near and not cool)):
                        ss.update(stage="blast", at=hm, run=run_k, low=run_low, peak=run_p, xs=[])
                        events.append(self.blast(t, tag, info[t], crossed))
                    elif mult >= cfg(e, "GB_HUNT_X", 1.5) and near and not cool:
                        ss.update(stage="hunt", at=hm, run=run_k, low=run_low, peak=run_p)
                        events.append(self.hunt(t, tag, info[t]))
                elif stage == "hunt":
                    if mult >= cfg(e, "GB_BLAST_X", 2) and (crossed or covering):
                        ss.update(stage="blast", xs=[])
                        events.append(self.blast(t, tag, info[t], crossed))
                if ss["stage"] == "blast":
                    new = [x for x in (3, 5, 10) if mult >= x and x not in ss.setdefault("xs", [])]
                    ss["xs"] += new
                    for x in new[-1:]:                       # one push, not one per step
                        if ss["at"] != hm:                   # the BLAST push of this minute already says it
                            events.append((f"💥 {name} {run_k:g} {t} now {mult:.1f}× ({x}×+)",
                                           [f"{name} {run_k:g} {t} ₹{run_low:g} → ₹{run_p:g} ({mult:.1f}×) · "
                                            f"index {spot:,.1f} · trap {trap:g} {'crossed' if crossed else f'{dist:+.0f}'}",
                                            self.oi_line]))
                if ss["stage"] in ("hunt", "blast") and run_k is not None:
                    pkv = ss.get("peak", run_p)
                    if dist > 0 and run_p <= run_low + (pkv - run_low) / 2:
                        events.append((f"❎ {name} {t} trap hunt FAILED",
                                       [f"index {spot:,.1f} back {'below' if t == 'CE' else 'above'} the "
                                        f"{t} sellers' wall {trap:g} ({dist:.0f} pts away)",
                                        f"{run_k:g} {t} ₹{run_p:g} (peak ₹{pkv:g}, low ₹{run_low:g}) — "
                                        f"gave back half · watching again in 10 min", self.oi_line]))
                        ss.update(stage="watch", fail_at=hm)
            parts.append(f"{t}{'★' if t == main else ''}: theta {cr(v['theta'])} · cheap {v['cheap']:g} "
                         f"₹{cur[(v['cheap'], t)][0]:g} · trap {trap:g} OI {lk(toi)} ({dist:+.0f}) "
                         f"{'writing✓' if writing else 'writing✗'} · next exp {lk(roll) if roll else '0'}"
                         + (f" · run {run_k:g} ₹{run_p:g} {mult:.1f}× low" if run_k is not None else "")
                         + (f" · {ss['stage'].upper()}" if ss["stage"] != "watch" else ""))
        # 🪤 trap set / moved
        if live and main and info:
            if not st.get("set_at"):
                st.update(set_at=hm, main=main, moved_at=hm)
                events.append(self.trap_set(main, info, th))
            elif (main != st.get("main") and hm_min(hm) - hm_min(st.get("moved_at", hm)) >= 30
                  and th[main] >= cfg(e, "GB_FLIP_RATIO", 1.3) * th["PE" if main == "CE" else "CE"]
                  and all(x.get("stage") == "watch" for x in st.get("side", {}).values())
                  and st.get("flips", 0) < int(cfg(e, "GB_MAX_FLIPS", 2))):
                st.update(main=main, moved_at=hm, flips=st.get("flips", 0) + 1)
                events.append(self.trap_set(main, info, th, moved=True))
        line = (f"[{hm}] {name} spot {spot:,.1f} · " + " | ".join(parts) + f" | {self.oi_line}"
                + ("" if live else f" · (signals {self.frm}–{self.to})"))
        return events, line

    # ── push texts ──
    def side_text(self, t: str, i: dict) -> list[str]:
        v = i["v"]
        return [f"{t} side: seller theta {cr(v['theta'])} · cheap {v['cheap']:g} {t} · trap (sellers' wall) "
                f"{i['trap']:g} OI {lk(i['toi'])}, {abs(i['dist']):.0f} pts {'away' if i['dist'] > 0 else 'crossed'}",
                f"   sellers adding: {'yes' if i['writing'] else 'no'} · next expiry OI at {i['trap']:g}: "
                f"{'+' if i['roll'] > 0 else ''}{lk(i['roll'])} {'(rolling ✓)' if i['roll'] > 0 else ''}"]

    def trap_set(self, main: str, info: dict, th: dict, moved: bool = False) -> tuple:
        other = "PE" if main == "CE" else "CE"
        ratio = th[main] / th[other] if th.get(other) else 0
        lines = [f"Main trap: {main} sellers ({'up' if main == 'CE' else 'down'} blast if they get hunted)"
                 + (f" · {ratio:.1f}× the {other} side" if ratio else "")]
        for t in (main, other):
            if t in info:
                lines += self.side_text(t, info[t])
        lines.append("Notify only — wait for 🎯 HUNT / 💥 BLAST.")
        return (f"🪤 {self.name} expiry — trap {'moved to' if moved else 'set:'} {main} side", lines)

    def hunt(self, t: str, tag: str, i: dict) -> tuple:
        return (f"🎯 {self.name} HUNT ON — {t} sellers ({tag})",
                [f"index {'up' if t == 'CE' else 'down'} towards the {t} sellers' wall {i['trap']:g} "
                 f"({abs(i['dist']):.0f} pts {'away' if i['dist'] > 0 else 'crossed'}, moved {i['moved']:+.0f} in 10 min)",
                 f"running: {i['run_k']:g} {t} ₹{i['run_low']:g} → ₹{i['run_p']:g} ({i['mult']:.1f}× low)"
                 + (f" · volume {i['vol_x']:.1f}× avg" if i["vol_x"] else ""),
                 f"trap OI {lk(i['toi'])} · {'sellers covering' if i['covering'] else 'no covering yet'}",
                 self.oi_line,
                 "watch for 💥 BLAST (2× and the wall breaks). Notify only."])

    def blast(self, t: str, tag: str, i: dict, crossed: bool) -> tuple:
        return (f"💥 {self.name} GAMMA BLAST {'↑' if t == 'CE' else '↓'} — {i['run_k']:g} {t} {i['mult']:.1f}×",
                [f"{i['run_k']:g} {t} ₹{i['run_low']:g} → ₹{i['run_p']:g} ({i['mult']:.1f}× its low)"
                 + (f" · volume {i['vol_x']:.1f}× avg" if i["vol_x"] else ""),
                 f"{t} sellers' wall {i['trap']:g} {'CROSSED' if crossed else 'not crossed yet'}"
                 f"{' · sellers covering (OI falling, premium rising)' if i['covering'] else ''} · {tag}",
                 self.oi_line,
                 "very fast and risky — premiums can fall back as fast. Notify only, no order placed."])


# ───────────────────────── data ─────────────────────────

def load_hist(p: pathlib.Path) -> list[tuple[str, dict]]:
    snaps: dict = {}
    if not p.exists():
        return []
    with p.open() as f:
        for r in csv.DictReader(f):
            s = snaps.setdefault(r["time"], {"spot": 0.0, "cur": {}, "nxt": {}})
            if r["type"] == "SPOT":
                s["spot"] = float(r["ltp"])
            elif r["type"] == "FUT":
                s["fut"] = (float(r["ltp"]), float(r["oi"]))
            else:
                s["cur" if r["exp"] == "cur" else "nxt"][(float(r["strike"]), r["type"])] = (
                    float(r["ltp"]), float(r["oi"]), float(r["vol"]))
    return sorted(snaps.items())


def snapshot(kite, name: str, ins: dict, spot: float, e: dict) -> tuple[dict, float, list]:
    cur_legs = [l for l in ins["legs"] if l["exp"] == "cur"]
    strikes = sorted({l["strike"] for l in cur_legs})
    step = min(b - a for a, b in zip(strikes, strikes[1:])) if len(strikes) > 1 else 50
    atm = min(strikes, key=lambda k: abs(k - spot))
    n = int(cfg(e, "GB_STRIKES", 20))
    keep = set(strikes[max(0, strikes.index(atm) - n): strikes.index(atm) + n + 1])
    legs = [l for l in ins["legs"] if l["strike"] in keep]
    q = {}
    keys = [f"{l['ex']}:{l['ts']}" for l in legs]
    fk = f"{ins['fut']['ex']}:{ins['fut']['ts']}" if ins.get("fut") else None
    if fk:
        keys_all = keys + [fk]
    else:
        keys_all = keys
    for i in range(0, len(keys_all), 400):
        q.update(kite.quote(keys_all[i:i + 400]))
    snap = {"spot": spot, "cur": {}, "nxt": {}}
    rows = []
    if fk and q.get(fk):
        snap["fut"] = (float(q[fk].get("last_price") or 0), float(q[fk].get("oi") or 0))
        rows.append(("", 0, "FUT", snap["fut"][0], snap["fut"][1], 0))
    for l, kq in zip(legs, keys):
        d = q.get(kq)
        if not d:
            continue
        v = (float(d.get("last_price") or 0), float(d.get("oi") or 0), float(d.get("volume") or 0))
        snap["cur" if l["exp"] == "cur" else "nxt"][(l["strike"], l["type"])] = v
        rows.append((l["exp"], l["strike"], l["type"]) + v)
    return snap, step, rows


# ───────────────────────── live / replay ─────────────────────────

def live(a, e: dict) -> None:
    now = datetime.datetime.now(IST)
    today, hm = now.date(), now.strftime("%H:%M")
    if not a.force and (now.weekday() >= 5 or not REC_FROM <= now.time() <= REC_TO):
        return
    names = names_of(e)
    kite = kite_of(e)
    try:
        ins_all = expiry_instr(kite, today, names, any_day=a.any_day)
    except Exception as ex:
        print(f"[{hm}] instruments failed — {ex!r}")
        return
    if not ins_all:
        return                                                   # no expiry today: silent
    day = DATA / str(today)
    day.mkdir(parents=True, exist_ok=True)
    lock = day / "run.lock"
    if lock.exists() and (datetime.datetime.now().timestamp() - lock.stat().st_mtime) < 55:
        return
    lock.touch()
    try:
        _live(a, e, now, today, hm, kite, ins_all, day)
    finally:
        lock.unlink(missing_ok=True)


def _live(a, e, now, today, hm, kite, ins_all, day) -> None:
    topic = e.get("GB_TOPIC") or e.get("OITR_TOPIC") or "oi-change-alert-index"
    if not a.force and not (day / "open.ok").exists():
        n0 = next(iter(ins_all))
        bars = kite.historical_data(INDEX[n0][2], datetime.datetime.combine(today, datetime.time(9, 15)),
                                    now.replace(tzinfo=None), "minute")
        if not bars:
            print(f"[{hm}] market closed today (no index candles)")
            return
        (day / "open.ok").touch()
    state_p = day / "state.json"
    if not state_p.exists() and not a.dry_run:
        print(f"===== Gamma trap {today} ({today:%A}) · expiry: {', '.join(ins_all)} =====")
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    spots = kite.quote([INDEX[n][1] for n in ins_all])
    for name, ins in ins_all.items():
        try:
            spot = float(spots[INDEX[name][1]]["last_price"])
            snap, step, rows = snapshot(kite, name, ins, spot, e)
            p = day / f"{name}.csv"
            hist = load_hist(p)
            hist = [x for x in hist if x[0] != hm] + [(hm, snap)]
            if not a.dry_run:
                new = not p.exists()
                with p.open("a", newline="") as f:
                    w = csv.writer(f)
                    if new:
                        w.writerow(COLS)
                    w.writerow([hm, "", 0, "SPOT", spot, 0, 0])
                    w.writerows([hm, *r] for r in rows)
            st = state.setdefault(name, {})
            events, line = Engine(name, e, st, step).run(hist)
            print(line)
            for title, lines in events:
                print(f"{title}\n" + "\n".join(f"   {x}" for x in lines))
                if not a.dry_run:
                    push(topic, title, "\n".join(lines))
        except Exception as ex:
            print(f"[{hm}] {name} scan failed — {ex!r}")
    if not a.dry_run:
        state_p.write_text(json.dumps(state))


def replay(e: dict, day_s: str, only: str | None) -> None:
    day = DATA / day_s
    for p in sorted(day.glob("*.csv")):
        name = p.stem
        if only and name != only.upper():
            continue
        hist = load_hist(p)
        if not hist:
            continue
        ks = sorted({k for _, s in hist for (k, _t) in s["cur"]})
        step = min(b - a for a, b in zip(ks, ks[1:])) if len(ks) > 1 else 50
        st: dict = {}
        eng = Engine(name, e, st, step)
        print(f"===== replay {name} {day_s} ({len(hist)} minutes) =====")
        n = 0
        for i in range(len(hist)):
            events, line = eng.run(hist[:i + 1])
            print(line)
            for title, lines in events:
                n += 1
                print(f"{title}\n" + "\n".join(f"   {x}" for x in lines))
        print(f"----- {name}: {n} pushes -----")


def main() -> None:
    ap = argparse.ArgumentParser(description="Expiry-day seller trap / gamma blast notifier (no orders)")
    ap.add_argument("--dry-run", action="store_true", help="scan and print, no push, nothing saved")
    ap.add_argument("--force", action="store_true", help="run outside market hours / skip the market-open check")
    ap.add_argument("--any-day", action="store_true", help="test: treat the nearest expiry as today's (use with --dry-run)")
    ap.add_argument("--replay", metavar="YYYY-MM-DD")
    ap.add_argument("--name", help="replay one index")
    ap.add_argument("--test-push", action="store_true")
    ap.add_argument("--set", nargs="*", default=[], help="override settings, e.g. --set GB_BLAST_X=3")
    a = ap.parse_args()
    e = env()
    for kv in a.set:
        k, _, v = kv.partition("=")
        e[k] = v
    if a.test_push:
        ok = push(e.get("GB_TOPIC") or e.get("OITR_TOPIC") or "oi-change-alert-index",
                  "🪤 Gamma trap bot test", "notifications work")
        print("sent" if ok else "not sent")
    elif a.replay:
        replay(e, a.replay, a.name)
    else:
        live(a, e)


if __name__ == "__main__":
    main()
