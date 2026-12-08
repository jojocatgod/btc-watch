import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import signals

def _bars(n=300, start=50000, step=-20):
    out, p = [], start
    for i in range(n):
        o = p; p = p + step + (60 if i % 7 == 0 else -15)
        out.append([1796000000 + i * 3600, o, max(o, p) + 80, min(o, p) - 80, p, 100])
    return out

def test_indicators_basic():
    b = _bars()
    assert signals.adx(b) > 0
    assert len(signals.group(b, 4)) in (75, 76)
    assert signals.regime_of(b)["r"] in ("down", "up", "range")

def test_build_shapes():
    b = _bars()
    d = [{"t": x[0], "o": x[1], "h": x[2], "l": x[3], "c": x[4]} for x in signals.group(b, 24)]
    e = signals.build(b, d, b[-1][4], {"p": min(x[3] for x in b)}, {"frd": -0.0001, "oi24h": -6, "cbp": 0.1, "dvol": 55}, {"signal_levels": {"cost": 52900, "pre_crash": 58890}})
    assert len(e["down"]) == 6 and len(e["up"]) == 6
    for s in e["strategies"]:
        assert s["stop"] < s["entry"] < s["tp"][0] <= s["tp"][1] and s["rr"] >= 1
    ps = [x["p"] for x in e["levels"]]
    assert ps == sorted(ps, reverse=True)

def test_build_needs_data():
    assert signals.build([], [], 1, None, {}, {}) is None

def test_backtest_runs_on_synthetic_history():
    import random, backtest
    random.seed(1)
    p, bars = 50000.0, []
    for i in range(1900):
        o = p; p *= 1 + random.gauss(0, 0.006)
        bars.append([1700000000 + i * 3600, o, max(o, p) * 1.002, min(o, p) * 0.998, p, 10])
    probs = backtest.run(bars)
    for by in probs.values():
        for v in by.values():
            assert 0 <= v["win"] <= 1 and v["n"] > 0

def test_combos_search_and_live():
    import random, combos
    random.seed(2)
    p, bars = 30000.0, []
    for i in range(3000):
        o = p; p *= 1 + random.gauss(0.0002, 0.006)
        bars.append([1600000000 + i * 3600, o, max(o, p) * 1.002, min(o, p) * 0.998, p, 50 + random.random() * 50])
    found = combos.search(bars, "1H", min_n=10)
    for c in found:
        assert combos.passes(c) and c["edge"]["test"] > 0
    fake = [{"key": "1H|ema200|none|ema12|atr|half|none", "tf": "1H", "mods": {"dir": "ema200", "loc": "none", "ent": "ema12", "stop": "atr", "exit": "half", "filt": "none"},
             "n": 40, "win": 0.5, "avg_r": 0.2, "avg_train": 0.2, "avg_test": 0.2, "n_test": 12, "t": 3.1, "by_regime": {}}]
    lv = combos.live(bars, None, fake, "up")
    assert lv and lv[0]["stop"] < lv[0]["entry"] < lv[0]["tp"][0] and len(lv[0]["roles"]) == 6

def test_pool_and_live_state():
    import random, combos
    random.seed(4)
    p, bars = 30000.0, []
    for i in range(2500):
        o = p; p *= 1 + random.gauss(0.0002, 0.006)
        bars.append([1600000000 + i * 3600, o, max(o, p) * 1.002, min(o, p) * 0.998, p, 50 + random.random() * 50])
    ok, every = combos.search(bars, "1H", min_n=10, with_all=True)
    pool = combos.pool_of(every, {every[0]["key"]: "eliminated"} if every else {})
    assert all(x["tier"] in combos.TIER_RANK and x["group_name"] for x in pool)
    st = combos.evaluate_all(bars, None, pool[:5])
    for v in st.values():
        assert v["stop"] < v["entry"] and 0 <= v["nok"] <= v["nc"]
