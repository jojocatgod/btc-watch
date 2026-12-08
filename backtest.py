#!/usr/bin/env python3
"""Backtest the strategy pool in signals.py on Coinbase 1H history, split by market regime.

Walk forward through the bars. Every STEP hours, compute the regime (4H, same rule as the live
engine) and the strategy setups from the data available at that moment only. A setup becomes a
trade if the entry price is reached within ENTRY_WINDOW hours; it wins if TP1 is hit before the
stop, loses if the stop is hit first (a bar touching both counts as a loss), and after HOLD hours
it is closed at the market (win if above entry). One open setup per strategy at a time.

Output: data/backtest.json
  {"updated", "period": [t0, t1], "bars", "probs": {strategy: {regime: {"win", "n", "avg_r"}}}}
The live engine reads probs[strategy][regime]; groups with fewer than MIN_N trades are left out
so the page keeps showing 「回测中」 rather than a number built on a handful of trades.
"""

import json
import os
import sys
import time
import urllib.request

import signals
import combos

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "data", "backtest.json")
STEP, ENTRY_WINDOW, HOLD, MIN_N = 4, 24, 72, 15
WIN_4H = 1200  # 1H bars used for the 4H regime (300 bars of 4H)
WIN_1H = 300   # 1H bars handed to the simple strategy pool
WIN_ALL = 1500  # 1H bars handed to the confluence strategies (EMA676, 4H EMA200 need the depth); same as the live collector
NOISE_RUNS = 5  # shuffled histories per timeframe for the luck baseline
COST = 0.0015  # fees 0.1 % round trip + 0.05 % slippage, charged on every trade


def fetch_history(days=730):
    """Coinbase returns at most 300 candles per call; page backwards."""
    end = int(time.time()) // 3600 * 3600
    start = end - days * 86400
    out = {}
    t = start
    while t < end:
        t2 = min(end, t + 300 * 3600)
        url = ("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600"
               f"&start={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))}"
               f"&end={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t2))}")
        req = urllib.request.Request(url, headers={"User-Agent": "btc-watch-backtest/1.0"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    rows = json.loads(r.read().decode())
                break
            except Exception:  # noqa: BLE001 - rate limit / transient
                time.sleep(2 + attempt * 3)
        else:
            rows = []
        for x in rows:
            out[x[0]] = [x[0], x[3], x[2], x[1], x[4], x[5]]
        t = t2
        time.sleep(0.35)
    return [out[k] for k in sorted(out)]


def simulate(bars, i, s):
    """Trade outcome in R for setup s created at bar i, or None if the entry was never reached."""
    entry, stop, tp = s["entry"], s["stop"], s["tp"][0]
    breakout = entry > bars[i][4]  # entry above the price = stop-buy; below = limit-buy
    j0 = None
    for j in range(i + 1, min(len(bars), i + 1 + ENTRY_WINDOW)):
        b = bars[j]
        if (breakout and b[2] >= entry) or (not breakout and b[3] <= entry):
            j0 = j
            break
    if j0 is None:
        return None
    risk = entry - stop
    for j in range(j0, min(len(bars), j0 + HOLD)):
        b = bars[j]
        if b[3] <= stop:
            return -1.0, j
        if b[2] >= tp:
            return (tp - entry) / risk, j
    j = min(len(bars), j0 + HOLD) - 1
    return (bars[j][4] - entry) / risk, j


def run(bars):
    stats, busy = {}, {}
    start = WIN_ALL
    for i in range(start, len(bars) - 1, STEP):
        h1 = bars[i - WIN_1H + 1:i + 1]
        reg4 = signals.regime_of(signals.group(bars[i - WIN_4H + 1:i + 1], 4))
        r1 = signals.regime_of(h1)
        low30 = {"p": min(b[3] for b in bars[max(0, i - 720):i + 1])}
        sm = signals.smc(h1[-200:], low30)
        price = h1[-1][4]
        tags = [reg4["r"]] + (["squeeze"] if (reg4.get("squeeze") or r1.get("squeeze")) else [])
        cands = signals.strategies(h1, price, r1, sm, low30)
        cands += [x for x in signals.confluence(bars[i - WIN_ALL + 1:i + 1], price, sm, low30) if x["ready"]]
        for s in cands:
            if busy.get(s["id"], -1) >= i or not any(t in s["fit"] for t in tags):
                continue
            res = simulate(bars, i, s)
            if res is None:
                continue
            r, j = res
            r -= s["entry"] * COST / max(1, s["entry"] - s["stop"])  # costs, in R
            busy[s["id"]] = j
            g = stats.setdefault(s["id"], {}).setdefault(reg4["r"], [])
            g.append(r)
    probs = {}
    for sid, by in stats.items():
        for rg, rs in by.items():
            probs.setdefault(sid, {})[rg] = {"win": round(sum(1 for r in rs if r > 0) / len(rs), 3),
                                              "n": len(rs), "avg_r": round(sum(rs) / len(rs), 2)}
    return probs


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 2200
    bars = fetch_history(days)
    if len(bars) < WIN_ALL + 200:
        print("not enough history", len(bars))
        return 1
    probs = run(bars[-730 * 24:])  # the simple pool: last 2 years, as before
    found, near, tested, noise, passed, cand_n, cards = {}, {}, {}, {}, {}, {}, {}
    pool = []
    try:  # last week's tiers, for the 升级/降级 marks on the pool page
        prev_tiers = {x["key"]: x["tier"] for x in json.load(open(OUT, encoding="utf-8")).get("pool", [])}
    except Exception:  # noqa: BLE001
        prev_tiers = {}
    for tf in ("1H", "4H", "1D"):
        b = combos.tf_bars(bars, None, tf)
        t0 = time.time()
        res, every = combos.search(b, tf, with_all=True)
        found[tf] = res[:15]
        passed[tf] = len(res)
        near[tf] = every[:10]
        tested[tf] = len(every)
        cards[tf] = combos.scorecard(every)
        cands = [x for x in every if combos.candidate(x) and not combos.passes(x)]
        noise_n, noise_c = [], []
        for seed in range(NOISE_RUNS):
            sb = combos.tf_bars(combos.shuffled(bars, seed), None, tf)
            ok_s, all_s = combos.search(sb, tf, with_all=True)
            noise_n.append(len(ok_s))
            noise_c.append(sum(1 for x in all_s if combos.candidate(x) and not combos.passes(x)))
        noise[tf] = {"passed": noise_n, "candidates": noise_c}
        cand_n[tf] = len(cands)
        # a tier is shown only if more combinations reach it on real data than on every shuffled history
        if len(res) <= max(noise_n):
            found[tf] = []
        # pool page: tiers above "observe" only count if this timeframe beats the luck level for that tier
        tf_pool = combos.pool_of(every, prev_tiers)
        for x in tf_pool:
            if x["tier"] == "validated" and len(res) <= max(noise_n):
                x["tier"] = "candidate"
            if x["tier"] == "candidate" and len(cands) <= max(noise_c):
                x["tier"] = "observe"
        pool += tf_pool
        if len(cands) > max(noise_c):
            for x in cands[:8]:
                x["tier"] = "candidate"
            found[tf] += cands[:8]
        print(f"{tf}: {len(b)} bars, {len(every)} combinations with enough trades, {len(res)} passed "
              f"(shuffled: {noise_n}); candidates {len(cands)} (shuffled: {noise_c}), {time.time() - t0:.0f}s")
    shown = {sid: {rg: v for rg, v in by.items() if v["n"] >= MIN_N} for sid, by in probs.items()}
    shown = {k: v for k, v in shown.items() if v}
    out = {"updated": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), "period": [bars[0][0], bars[-1][0]],
           "bars": len(bars), "rules": {"step_h": STEP, "entry_window_h": ENTRY_WINDOW, "hold_h": HOLD, "min_n": MIN_N, "cost": COST},
           "probs": shown, "all": probs,
           "combos": [c for tf in ("1H", "4H", "1D") for c in found[tf]],
           "combo_near": near, "combo_tested": tested, "combo_noise": noise,
           "combo_passed_raw": passed, "combo_candidates_raw": cand_n, "modules": cards, "pool": pool,
           "combo_rules": {"cost": combos.COST, "split": 0.7, "min_n": 30, "t_min": 3, "hold_bars": combos.HOLD}}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(probs, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
