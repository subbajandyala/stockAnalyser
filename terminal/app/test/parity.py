"""The view app's own maths against the bots' Python rules. Run: python terminal/app/test/parity.py <node> [oi_trend_bot.py]"""
import ast, json, math, pathlib, random, subprocess, sys
APP = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP.parent / "server"))
import server as S  # noqa: E402

node, bot = sys.argv[1], pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else None
if bot:
    S.ROOT = bot.parent.parent
else:
    S.bot_rules = lambda: {"candle3": lambda *a: None}
js = lambda code, data: json.loads(subprocess.run([node, "-e", code + ";process.stdout.write(JSON.stringify(out))"], input=json.dumps(data),   # noqa: E731
                                                  capture_output=True, text=True, check=True, cwd=APP).stdout)
READ = "const d=JSON.parse(require('fs').readFileSync(0));"
n = 0
for seed in range(24):
    R = random.Random(seed)
    p, rows, base = 25000.0, [], 1767345300                        # 09:15 on two weekdays
    for day in (0, 86400):
        for i in range(375):
            o = p
            c = round((o + R.gauss(0, 6) + 9 * math.sin(i / (5 + seed))) / (0.05 if seed % 2 else 1)) * (0.05 if seed % 2 else 1)
            hi, lo = max(o, c) + abs(R.gauss(0, 4)), min(o, c) - abs(R.gauss(0, 4))
            rows.append([base + day + i * 60, round(o, 2), round(hi, 2), round(lo, 2), round(c, 2)])
            p = c
    for tf in (1, 3, 5, 15):
        up = rows[-1][0] + 60
        a = S.marks(rows, tf, up, {}, {})
        b = js(READ + "const out=require('./view/patterns').marks(d.r,d.tf,d.up)", {"r": rows, "tf": tf, "up": up})
        a = [dict(x, bot=False) for x in a]
        strong = {"Strong bull candle", "Strong bear candle"}      # added by the owner's bot rules, not part of this app
        pick = lambda l: [(x["t"], sorted(set(x["names"]) - strong), x["side"] if x["side"] != "neutral" else "", len(x["lines"])) for x in l]   # noqa: E731
        A = {x["t"]: x for x in a}
        for x in b:
            y = A[x["t"]]
            assert set(x["names"]) <= set(y["names"]), (seed, tf, x, y)
            assert len(x["lines"]) == len(y["lines"]) and all(abs(q - w) < 0.011 for l1, l2 in zip(x["lines"], y["lines"]) for q, w in zip(l1, l2)), (x, y)
        got = {x["t"]: set(x["names"]) for x in b}
        for x in a:
            if not bot:
                assert set(x["names"]) == got.get(x["t"], set()), (seed, tf, x)
        n += len(b)
print("patterns the same:", n)

if bot:
    want = {"ltp_classify", "weight", "bias", "walls", "pivots", "supertrend", "ladder"}
    body = [x for x in ast.parse(bot.read_text()).body if (isinstance(x, ast.FunctionDef) and x.name in want) or
            (isinstance(x, ast.Assign) and "BEAR_CATS" in ast.unparse(x))]
    P = {}
    exec(compile(ast.fix_missing_locations(ast.Module([ast.ImportFrom("__future__", [ast.alias("annotations")], 0), *body], [])), "b", "exec"), P)
    for seed in range(30):
        R = random.Random(seed)
        keys = [(25000.0 + 50 * k, t) for k in range(-5, 6) for t in ("CE", "PE")]
        steps, cur = [], {k: [float(R.randrange(100, 9000)), R.uniform(5, 300)] for k in keys}
        for _ in range(60):
            for k in keys:
                if R.random() < 0.7:
                    cur[k] = [max(0, cur[k][0] + R.randrange(-300, 320)), round(max(0, cur[k][1] + R.choice((0, R.gauss(0, 5)))), 2)]
            steps.append({k: list(v) for k, v in cur.items()})
        ref, acc = {}, {}
        for s in steps:
            per = {k: {"oi": v[0], "ltp": v[1]} for k, v in s.items()}
            P["ltp_classify"](per, ref, acc, 25000.0, 50, 0.5)
        bars = [[25000 + R.gauss(0, 60) + 20, 24950 + R.gauss(0, 20), 24990 + R.gauss(0, 15)] for _ in range(90)]
        bars = [[max(b), min(b), b[2]] for b in bars]
        lv = [[x, m] for x, m in P["pivots"](25210.4, 24960.2, 25101.3)] + [[25210.4, "PDH"], [24960.2, "PDL"]]
        spot = 25000 + R.uniform(-200, 200)
        out = js(READ + """const O=require('./view/oi');const ref=new Map(),acc={bear:0,bull:0};let per;
          for(const s of d.steps){per=new Map(s.map(([k,o,l])=>[k,{oi:o,ltp:l}]));O.classify(per,ref,acc)}
          const out={acc,b:O.bias(acc.bear,acc.bull),w:O.walls(per,d.spot),st:O.supertrend(d.bars),lad:O.ladder(O.pivots(25210.4,24960.2,25101.3),d.spot)}""",
                 {"steps": [[[f"{k[0]:g}|{k[1]}", *v] for k, v in s.items()] for s in steps], "spot": spot, "bars": bars})
        assert abs(out["acc"]["bear"] - acc["bear"]) < 1e-6 and abs(out["acc"]["bull"] - acc["bull"]) < 1e-6
        b = P["bias"](acc["bear"], acc["bull"])
        assert out["b"]["bias"] == b[0] and abs(out["b"]["diff"] - b[1]) <= 0.51
        w = P["walls"](per, spot)
        assert out["w"] == (list(w) if None not in w else None), (out["w"], w)
        assert abs(out["st"] - P["supertrend"]([tuple(x) for x in bars])) < 1e-6
        L = P["ladder"](lv, spot)
        assert [x[1] for x in out["lad"]] == [x[1] for x in L] and all(abs(x[0] - y[0]) <= 0.51 for x, y in zip(out["lad"], L)), (out["lad"], L)
    print("OI, walls and levels the same: 30 made-up days")
