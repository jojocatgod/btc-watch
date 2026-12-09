#!/usr/bin/env python3
"""Backtest the strategy pool in signals.py on Coinbase 1H history, split by market regime.

Walk forward through the bars. Every STEP hours, compute the regime (4H, same rule as the live
engine) and the strategy setups from the data available at that moment only. A setup becomes a
trade if the entry price is reached within ENTRY_WINDOW hours; it wins if TP1 is hit before the
stop, loses if the stop is hit first (a bar touching both counts as a loss), and after HOLD hours
it is closed at the market (win if above entry). One open setup per strategy at a time.

Output: data/backtest.json
  {"updated", "period": [t0, t1], "bars", "probs": {strategy: {regime: {"win", "n", "avg_r"}}}}
  Combination keys: spot = "1H|…" (long only); contract = "1H|fut-long|…" / "1H|fut-short|…" (funding charged).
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


def fetch_funding(t0, t1):
    """Deribit BTC-PERPETUAL funding history → [(ts, rate per 8h)], hourly. Paged by 30 days; None if unreachable
    (the backtest then assumes 0.01 % per 8h, longs paying)."""
    out, t = [], t0
    fails = 0
    while t < t1:
        t2 = min(t1, t + 720 * 3600)
        url = ("https://www.deribit.com/api/v2/public/get_funding_rate_history?instrument_name=BTC-PERPETUAL"
               f"&start_timestamp={t * 1000}&end_timestamp={t2 * 1000}")
        req = urllib.request.Request(url, headers={"User-Agent": "btc-watch-backtest/1.0"})
        rows = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    rows = json.loads(r.read().decode()).get("result") or []
                break
            except Exception:  # noqa: BLE001
                time.sleep(2 + attempt * 3)
        if rows is None:
            fails += 1
            if fails >= 3 and not out:
                return None
        for x in rows or []:
            v = x.get("interest_8h")
            if v is not None:
                out.append((int(x["timestamp"]) // 1000, float(v)))
        t = t2
        time.sleep(0.2)
    return sorted(set(out)) or None


def simulate(bars, i, s, fcum=None):
    """Trade outcome in R for setup s created at bar i, or None if the entry was never reached.
    Short setups (stop above entry) are mirrored; fcum (cumulative funding a long pays per bar) charges the
    perpetual's funding: shorts receive it."""
    entry, stop, tp = s["entry"], s["stop"], s["tp"][0]
    sg = 1 if stop < entry else -1
    breakout = sg * (entry - bars[i][4]) > 0  # entry beyond the price in our direction = stop order; else limit
    j0 = None
    for j in range(i + 1, min(len(bars), i + 1 + ENTRY_WINDOW)):
        b = bars[j]
        hit_up, hit_dn = b[2] >= entry, b[3] <= entry
        if (sg > 0 and ((breakout and hit_up) or (not breakout and hit_dn))) or (sg < 0 and ((breakout and hit_dn) or (not breakout and hit_up))):
            j0 = j
            break
    if j0 is None:
        return None
    risk = sg * (entry - stop)
    fund = (lambda j: sg * (fcum[j] - fcum[j0]) * entry / risk) if fcum else (lambda j: 0.0)
    for j in range(j0, min(len(bars), j0 + HOLD)):
        b = bars[j]
        if (b[3] <= stop) if sg > 0 else (b[2] >= stop):
            return -1.0 - fund(j), j
        if (b[2] >= tp) if sg > 0 else (b[3] <= tp):
            return sg * (tp - entry) / risk - fund(j), j
    j = min(len(bars), j0 + HOLD) - 1
    return sg * (bars[j][4] - entry) / risk - fund(j), j


def run(bars, fund_pts=None):
    """Simple pool + hand-built confluence strategies; short setups are contract trades and pay funding."""
    F = combos.features(bars, combos.align_fund(bars, fund_pts) if fund_pts else None) if len(bars) > 1 else None
    fcum = F["fcum"] if F else None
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
        cands += signals.strategies_short(h1, price, r1, sm, {"p": max(b[2] for b in bars[max(0, i - 720):i + 1])})
        cands += [x for x in signals.confluence(bars[i - WIN_ALL + 1:i + 1], price, sm, low30) if x["ready"]]
        for s in cands:
            if busy.get(s["id"], -1) >= i or not any(t in s["fit"] for t in tags):
                continue
            res = simulate(bars, i, s, fcum if s.get("side") == "short" else None)
            if res is None:
                continue
            r, j = res
            r -= s["entry"] * COST / max(1, abs(s["entry"] - s["stop"]))  # costs, in R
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
    fund_pts = fetch_funding(bars[0][0], bars[-1][0] + 3600)
    fsrc = {"src": "deribit", "n": len(fund_pts), "from": fund_pts[0][0], "avg_8h": round(sum(v for _, v in fund_pts) / len(fund_pts), 6)} if fund_pts else {"src": "assumed", "rate_8h": combos.FUND_ASSUMED}
    print("funding:", fsrc)
    probs = run(bars[-730 * 24:], fund_pts)  # the simple pool: last 2 years, as before
    found, near, tested, noise, passed, cand_n, cards = {}, {}, {}, {}, {}, {}, {}
    pool = []
    try:  # last week's tiers, for the 升级/降级 marks on the pool page
        prev_tiers = {x["key"]: x["tier"] for x in json.load(open(OUT, encoding="utf-8")).get("pool", [])}
    except Exception:  # noqa: BLE001
        prev_tiers = {}
    noise_bars = [combos.shuffled(bars, seed) for seed in range(NOISE_RUNS)]
    for tf in ("1H", "4H", "1D"):
        b = combos.tf_bars(bars, None, tf)
        fund = combos.align_fund(b, fund_pts) if fund_pts else None
        F = combos.features(b, fund)
        noise_F = []
        for sb0 in noise_bars:  # same funding series by position: shuffling removes any link to price, as intended
            sb = combos.tf_bars(sb0, None, tf)
            noise_F.append((sb, combos.features(sb, fund)))
        for mkt, side in combos.MARKETS:
            ck = combos.cat_key(tf, mkt, side)
            t0 = time.time()
            res, every = combos.search(b, tf, with_all=True, side=side, mkt=mkt, F=F)
            found[ck] = res[:15]
            passed[ck] = len(res)
            near[ck] = every[:10]
            tested[ck] = len(every)
            cards[ck] = combos.scorecard(every, side)
            cands = [x for x in every if combos.candidate(x) and not combos.passes(x)]
            noise_n, noise_c = [], []
            for sb, sF in noise_F:
                ok_s, all_s = combos.search(sb, tf, with_all=True, side=side, mkt=mkt, F=sF)
                noise_n.append(len(ok_s))
                noise_c.append(sum(1 for x in all_s if combos.candidate(x) and not combos.passes(x)))
            noise[ck] = {"passed": noise_n, "candidates": noise_c}
            cand_n[ck] = len(cands)
            # a tier is shown only if more combinations reach it on real data than on every shuffled history
            if len(res) <= max(noise_n):
                found[ck] = []
            # pool page: spot keeps 40 per timeframe; the contract market 20 long + 20 short
            tf_pool = combos.pool_of(every, prev_tiers, per_tf=40 if mkt == "spot" else 20)
            for x in tf_pool:
                if x["tier"] == "validated" and len(res) <= max(noise_n):
                    x["tier"] = "candidate"
                if x["tier"] == "candidate" and len(cands) <= max(noise_c):
                    x["tier"] = "observe"
            pool += tf_pool
            if len(cands) > max(noise_c):
                for x in cands[:8]:
                    x["tier"] = "candidate"
                found[ck] += cands[:8]
            print(f"{ck}: {len(b)} bars, {len(every)} combinations with enough trades, {len(res)} passed "
                  f"(shuffled: {noise_n}); candidates {len(cands)} (shuffled: {noise_c}), {time.time() - t0:.0f}s")
    shown = {sid: {rg: v for rg, v in by.items() if v["n"] >= MIN_N} for sid, by in probs.items()}
    shown = {k: v for k, v in shown.items() if v}
    out = {"updated": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), "period": [bars[0][0], bars[-1][0]],
           "bars": len(bars), "rules": {"step_h": STEP, "entry_window_h": ENTRY_WINDOW, "hold_h": HOLD, "min_n": MIN_N, "cost": COST},
           "probs": shown, "all": probs,
           "combos": [c for c in (x for v in found.values() for x in v)],
           "combo_near": near, "combo_tested": tested, "combo_noise": noise,
           "combo_passed_raw": passed, "combo_candidates_raw": cand_n, "modules": cards, "pool": pool,
           "funding": fsrc,
           "combo_rules": {"cost": combos.COST, "split": 0.7, "min_n": 30, "t_min": 3, "hold_bars": combos.HOLD,
                           "markets": {"spot": "只做多，无资金费率", "fut": "多空都做，按 Deribit 永续资金费率逐小时计入（多付空收）"}}}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(probs, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
